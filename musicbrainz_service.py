"""MusicBrainz: genres at ARTIST level (recordings are rarely tagged).

It allows about 1 request per second, so lookups are batched: one request turns the ISRCs of many
artists into their identifiers (MBIDs), and another one fetches the tags of all of them.
"""
import re
import urllib.parse
from pathlib import Path

from genre_service import normalize
from sources_service import Cache, SourceUnavailable, http_json

API = "https://musicbrainz.org/ws/2"
GAP = 1.1
BATCH = 20               # artists per batch
ISRCS_PER_ARTIST = 2
MAX_FAILURES = 2
CACHE_FILE = Path(__file__).with_name(".musicbrainz_cache.json")


def _search(entity, query, limit):
    params = urllib.parse.urlencode({"query": query, "limit": limit, "fmt": "json"})
    return (http_json(f"{API}/{entity}?{params}", GAP) or {}).get(f"{entity}s", [])


def _esc(text):
    return re.sub(r'(["\\])', r"\\\1", text)


def _tags(artist):
    return [[t["name"], float(max(t.get("count") or 0, 1))] for t in artist.get("tags") or [] if t.get("name")]


class MusicBrainzGenres:
    key, label, cap = "musicbrainz", "MusicBrainz", 95

    def __init__(self, cache=None):
        self.cache = cache or Cache(CACHE_FILE)

    def accepts(self, artist):
        return artist["primary"]

    def lookup(self, artists):
        """Batches by ISRC first, then the remaining artists one by one by name.

        A request that fails is skipped, so that one bad moment doesn't end the whole search. After
        MAX_FAILURES in a row the server is considered down.
        """
        by_name, skipped, failures = [], 0, 0
        for start in range(0, len(artists), BATCH):
            chunk = artists[start:start + BATCH]
            try:
                ids = self._ids_by_isrc(chunk)
                tags = self._tags_by_id(set(ids.values()))
            except SourceUnavailable:
                skipped, failures = skipped + len(chunk), failures + 1
                if failures == MAX_FAILURES:
                    raise
                continue
            finally:
                self.cache.save()
            failures = 0
            by_name += [a for a in chunk if a["key"] not in ids]
            for artist in chunk:
                if artist["key"] in ids:
                    yield artist["key"], tags[ids[artist["key"]]]
        for artist in by_name:
            try:
                mbid = self._id_by_name(artist["name"])
                tags = self._tags_by_id({mbid}) if mbid else {}
            except SourceUnavailable:
                skipped, failures = skipped + 1, failures + 1
                if failures == MAX_FAILURES:
                    raise
                continue
            finally:
                self.cache.save()
            failures = 0
            yield artist["key"], tags.get(mbid, [])
        if skipped:
            raise SourceUnavailable("it is too busy to answer every request")

    def _ids_by_isrc(self, artists):
        """{artist key: MBID}. An ISRC identifies the recording, so namesakes are not mixed up."""
        wanted = {}
        for artist in artists:
            isrcs = [(r["isrc"].upper(), r) for r in artist["tracks"]
                     if re.fullmatch(r"[A-Za-z0-9]{12}", r.get("isrc") or "")]
            wanted[artist["key"]] = isrcs[:ISRCS_PER_ARTIST]
        credits, missing = {}, []
        for isrc in dict.fromkeys(i for pairs in wanted.values() for i, _ in pairs):
            hit, value = self.cache.get(f"isrc:{isrc}")
            if hit:
                credits[isrc] = value
            else:
                missing.append(isrc)
        if missing:
            for recording in _search("recording", f"isrc:({' OR '.join(missing)})", 100):
                credit = [[c["artist"]["id"], c["artist"].get("name", ""), c.get("name", "")]
                          for c in recording.get("artist-credit", []) if (c.get("artist") or {}).get("id")]
                for isrc in recording.get("isrcs", []):
                    if isrc in missing and credit:
                        credits.setdefault(isrc, credit)
            for isrc in missing:
                if isrc in credits:
                    self.cache.set(f"isrc:{isrc}", credits[isrc])
        ids = {}
        for artist in artists:
            target = normalize(artist["name"])
            for isrc, row in wanted[artist["key"]]:
                credit = credits.get(isrc) or []
                match = next((mbid for mbid, name, credited in credit
                              if target in (normalize(name), normalize(credited))), None)
                # A single artist on both sides: it is the same one, even if the name is spelled differently.
                if not match and len(credit) == 1 and len(row.get("artist_list") or []) == 1:
                    match = credit[0][0]
                if match:
                    ids[artist["key"]] = match
                    break
        return ids

    def _id_by_name(self, name):
        """Search by exact name. If there are namesakes that can't be told apart, don't guess."""
        target = normalize(name)
        hit, value = self.cache.get(f"name:{target}")
        if hit:
            return value
        exact = [a for a in _search("artist", f'artist:"{_esc(name)}"', 25)
                 if normalize(a.get("name", "")) == target]
        candidates = exact if len(exact) == 1 else [a for a in exact if a.get("tags")]
        if len(candidates) != 1:
            return None
        self.cache.set(f"name:{target}", candidates[0]["id"])
        self.cache.set(f"artist:{candidates[0]['id']}", _tags(candidates[0]))
        return candidates[0]["id"]

    def _tags_by_id(self, mbids):
        out, missing = {}, []
        for mbid in sorted(mbids):
            hit, value = self.cache.get(f"artist:{mbid}")
            if hit:
                out[mbid] = value
            else:
                missing.append(mbid)
        if missing:
            found = {a["id"]: _tags(a) for a in _search("artist", f"arid:({' OR '.join(missing)})", 100)}
            for mbid in missing:
                out[mbid] = found.get(mbid, [])
                self.cache.set(f"artist:{mbid}", out[mbid])
        return out
