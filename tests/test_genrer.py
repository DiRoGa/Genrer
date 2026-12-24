"""Offline tests: python -m unittest discover tests"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import spotipy

sys.path.insert(0, str(Path(__file__).parents[1]))
import motion  # noqa: E402
import musicbrainz_service as mb  # noqa: E402
import spotify_service as spot  # noqa: E402
import stats_tab as stats  # noqa: E402
from genre_pipeline import assign, new_state, resolve, split_by_genre  # noqa: E402
from genre_service import GENRES, UNCLASSIFIED, classify_tags, match_family, normalize  # noqa: E402
from sources_service import Cache, SourceUnavailable  # noqa: E402


def row(n, artist, isrc="", artist_id=None):
    return {"uri": f"spotify:track:{n}", "title": f"Song {n}", "artists": artist, "isrc": isrc,
            "artist_list": [{"id": artist_id or artist, "name": artist}], "source": "My list"}


class FakeSource:
    key, label, cap = "fake", "Fake", 90

    def __init__(self, tags, fail_after=None):
        self.tags, self.fail_after, self.asked = tags, fail_after, []

    def accepts(self, artist):
        return True

    def lookup(self, artists):
        for n, artist in enumerate(artists):
            if n == self.fail_after:
                raise SourceUnavailable("limit")
            self.asked.append(artist["name"])
            yield artist["key"], self.tags.get(artist["name"], [])


class Genres(unittest.TestCase):
    def test_most_specific_term_wins(self):
        self.assertEqual(match_family("latin trap")[0], "Latin")
        self.assertEqual(match_family("indie pop")[0], "Pop")
        self.assertIsNone(match_family("seen live"))

    def test_weighted_vote(self):
        self.assertEqual(classify_tags([("rock", 5), ("pop", 1)])["family"], "Rock & Metal")
        self.assertIsNone(classify_tags([]))

    def test_normalize_keeps_other_alphabets(self):
        self.assertEqual(normalize("ROSALÍA"), "rosalia")
        self.assertNotEqual(normalize("椎名林檎"), normalize("宇多田ヒカル"))


class Pipeline(unittest.TestCase):
    rows = [row(1, "A"), row(2, "B"), row(3, "A"), row(4, "C")]

    def test_split_and_unclassified(self):
        state = new_state()
        source = FakeSource({"A": [("rock", 1)], "B": [("salsa", 1)]})
        resolve(self.rows, state, [source])
        self.assertEqual(source.asked, ["A", "B", "C"])  # each artist only once
        labels = {uri: x["label"] for uri, x in assign(self.rows, state).items()}
        self.assertEqual(split_by_genre(self.rows, labels), {
            "Rock & Metal": ["spotify:track:1", "spotify:track:3"],
            "Latin": ["spotify:track:2"], UNCLASSIFIED: ["spotify:track:4"]})

    def test_interrupted_source_can_resume(self):
        state = new_state()
        resolve(self.rows, state, [FakeSource({"A": [("rock", 1)]}, fail_after=1)])
        self.assertIn("fake", state["unavailable"])
        retry = FakeSource({"B": [("jazz", 1)]})
        resolve(self.rows, state, [retry])
        self.assertEqual(retry.asked, ["B", "C"])
        self.assertEqual(state["unavailable"], {})


class MusicBrainz(unittest.TestCase):
    def lookup(self, rows, responses):
        from genre_pipeline import collect_artists
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(mb, "_search", side_effect=lambda e, q, n: responses(e, q)):
            source = mb.MusicBrainzGenres(Cache(Path(folder) / "c.json"))
            return dict(source.lookup(list(collect_artists(rows).values())))

    def test_isrc_batch(self):
        calls = []

        def responses(entity, query):
            calls.append(query)
            if entity == "recording":
                return [{"isrcs": ["AAAAA0000001"], "artist-credit": [{"artist": {"id": "m1", "name": "A"}}]},
                        {"isrcs": ["AAAAA0000002"], "artist-credit": [{"artist": {"id": "m2", "name": "B"}}]}]
            return [{"id": "m1", "tags": [{"name": "rock", "count": 3}]}, {"id": "m2"}]
        out = self.lookup([row(1, "A", "AAAAA0000001"), row(2, "B", "AAAAA0000002")], responses)
        self.assertEqual(out, {"A": [["rock", 3.0]], "B": []})
        self.assertEqual(len(calls), 2)

    def test_ambiguous_name_is_not_guessed(self):
        def responses(entity, query):
            return [{"id": "m1", "name": "A", "tags": [{"name": "rock", "count": 1}]},
                    {"id": "m2", "name": "A", "tags": [{"name": "salsa", "count": 1}]}]
        self.assertEqual(self.lookup([row(1, "A")], responses), {"A": []})


    def test_one_failed_batch_does_not_end_the_search(self):
        from genre_pipeline import collect_artists
        rows = [row(n, f"A{n}", f"AAAAA00000{n:02d}") for n in range(45)]  # three batches
        failed = []

        def search(entity, query, limit):
            if entity == "recording":
                if not failed:
                    failed.append(query)
                    raise SourceUnavailable("busy")
                return [{"isrcs": [f"AAAAA00000{n:02d}"], "artist-credit": [{"artist": {"id": f"m{n}", "name": f"A{n}"}}]}
                        for n in range(45)]
            return [{"id": f"m{n}", "tags": [{"name": "rock", "count": 1}]} for n in range(45)]
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(mb, "_search", side_effect=search):
            state = new_state()
            resolve(rows, state, [mb.MusicBrainzGenres(Cache(Path(folder) / "c.json"))])
            self.assertEqual(len(state["results"]), 25)
            self.assertIn("musicbrainz", state["unavailable"])
            resolve(rows, state, [mb.MusicBrainzGenres(Cache(Path(folder) / "c.json"))])
        self.assertEqual((len(state["results"]), state["unavailable"]), (45, {}))
        self.assertEqual(len(collect_artists(rows)), 45)


class Wikidata(unittest.TestCase):
    def test_genres_by_spotify_id(self):
        import wikidata_service as wd
        known, unknown = "a" * 22, "b" * 22
        answer = {"results": {"bindings": [{"id": {"value": known}, "genre": {"value": "salsa music"}}]}}
        with mock.patch.object(wd, "http_json", return_value=answer):
            out = dict(wd.WikidataGenres().lookup([{"id": known, "key": known}, {"id": unknown, "key": unknown}]))
        self.assertEqual(out, {known: [("salsa music", 1.0)], unknown: []})
        self.assertFalse(wd.WikidataGenres().accepts({"id": None}))


class Stats(unittest.TestCase):
    def songs(self, *specs):
        return [{**row(n, artist), "year": year, "minutes": minutes} for n, (artist, year, minutes) in enumerate(specs)]

    def test_facts(self):
        rows = self.songs(("A", "1970", 3), ("A", "1990", 2.5), ("B*", "2020-01-01", 10))
        labels = dict(zip((r["uri"] for r in rows), ("Pop", "Pop", "Jazz")))
        found = dict(stats.facts(rows, labels))
        self.assertIn("**Pop** leads with 2 songs, 67%", found["Your sound"])
        self.assertIn("**A** appears most, in 2 songs", found["Your artists"])
        self.assertIn("span 50 years", found["Time travel"])
        self.assertIn("B\\*", found["Time travel"])
        self.assertIn("(10:00)", found["Short and long"])
        self.assertNotIn("Old and new", found)  # too few songs per genre

    def test_ties_are_not_presented_as_winners(self):
        rows = self.songs(("A", "", 0), ("A", "", 0), ("B", "", 0), ("B", "", 0))
        labels = dict(zip((r["uri"] for r in rows), ("Pop", "Pop", "Jazz", "Jazz")))
        found = dict(stats.facts(rows, labels))
        self.assertIn("level at the top", found["Your sound"])
        self.assertIn("**A** and **B** are tied at the top", found["Your artists"])
        self.assertEqual(set(found), {"Your sound", "Your artists"})

    def test_no_data(self):
        rows = self.songs(("A", "", 0))
        self.assertEqual(stats.facts(rows, {rows[0]["uri"]: UNCLASSIFIED}),
                         [("Your artists", "Every artist appears just once.")])
        self.assertEqual((stats.length(125), stats.length(3000), stats.clock(2.999)), ("2 h 5 min", "2 days 2 h", "3:00"))


class Motion(unittest.TestCase):
    def test_every_genre_has_a_mood(self):
        self.assertEqual(set(motion.MOODS), set(GENRES) - {UNCLASSIFIED})


class Spotify(unittest.TestCase):
    def test_parse_playlist_id(self):
        for value in ("abc123", "spotify:playlist:abc123", "https://open.spotify.com/intl-es/playlist/abc123?si=x"):
            self.assertEqual(spot.parse_playlist_id(value), "abc123")
        with self.assertRaises(ValueError):
            spot.parse_playlist_id("https://open.spotify.com/album/abc123")

    def test_fetch_reads_both_fields_and_skips_the_rest(self):
        track = {"uri": "spotify:track:1", "name": "x", "artists": [{"id": "a", "name": "A"}]}
        sp = mock.Mock()
        sp.playlist.return_value = {"name": "List"}
        sp.playlist_items.return_value = {"total": 5, "next": "url", "items": [
            {"item": track}, {"track": track}, {"item": None}, {"item": {"uri": "spotify:local:x"}}]}
        sp.next.return_value = {"next": None, "items": [{"track": {**track, "uri": "spotify:track:2"}}]}
        rows, sources = spot.fetch_playlists(sp, ["id"])
        self.assertEqual([r["uri"] for r in rows], ["spotify:track:1", "spotify:track:2"])
        self.assertEqual(sources, [{"name": "List", "total": 5}])

    def test_create_in_chunks_and_report_failure(self):
        sp = mock.Mock()
        sp.current_user_playlist_create.return_value = {"id": "p", "external_urls": {"spotify": "u"}}
        sp.playlist_add_items.side_effect = [None, None, None, spotipy.SpotifyException(500, -1, "x")]
        specs = [{"name": "a", "uris": ["t"] * 250}, {"name": "b", "uris": ["t"]}, {"name": "c", "uris": ["t"]}]
        out = list(spot.create_playlists(sp, specs, False, ""))
        self.assertEqual([len(c.args[1]) for c in sp.playlist_add_items.call_args_list], [100, 100, 50, 1])
        self.assertEqual([(r["added"], bool(r["error"])) for r in out], [(250, False), (0, True)])

    def test_short_rate_limit_is_retried_and_long_one_is_not(self):
        def limited(seconds):
            return spotipy.SpotifyException(429, -1, "x", headers={"Retry-After": seconds})
        with mock.patch.object(spot.time, "sleep"):
            self.assertEqual(spot._call(mock.Mock(side_effect=[limited("2"), "ok"])), "ok")
            with self.assertRaises(spotipy.SpotifyException):
                spot._call(mock.Mock(side_effect=[limited("9000"), "ok"]))


if __name__ == "__main__":
    unittest.main()
