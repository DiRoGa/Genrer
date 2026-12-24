"""HTTP and cache helpers for external sources, plus the optional sources (Deezer, iTunes).

A genre source is any object with:
  key, label, cap          identifier, display name and maximum confidence
  accepts(artist)          whether it can look up that artist
  lookup(artists)          yields (artist["key"], [(tag, weight), …]); an empty list means no data
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from genre_service import classify_tags, normalize

POS_TTL = 90 * 86400   # results with data
NEG_TTL = 7 * 86400    # "no data": tried again after a week
_last = {}


def _ua():  # read when called, once .env is loaded
    return {"User-Agent": f"Genrer/1.0 ( {os.getenv('MUSICBRAINZ_CONTACT') or 'local genre curation'} )",
            "Accept": "application/json"}


class SourceUnavailable(Exception):
    """The source is down or refusing requests: stop querying it for this run."""


class Cache:
    """JSON cache on disk. Only use it with sources whose license allows storing data."""

    def __init__(self, path):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def get(self, key):
        """Return (found, value)."""
        item = self.data.get(key)
        if not item or time.time() - item["t"] > (POS_TTL if item["v"] else NEG_TTL):
            return False, None
        return True, item["v"]

    def set(self, key, value):
        self.data[key] = {"t": time.time(), "v": value}

    def save(self):
        try:
            self.path.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


def http_json(url, gap, timeout=20, retries=15):
    """GET JSON, leaving `gap` seconds between calls to the same host. None on 404.

    On 429/503 it waits as long as Retry-After asks (at least 1 to 5 s, growing) and tries again. It takes
    many attempts because MusicBrainz refuses random requests when it is busy, whoever sends them.
    """
    host = urllib.parse.urlparse(url).netloc
    for attempt in range(retries + 1):
        wait = gap - (time.monotonic() - _last.get(host, float("-inf")))
        if wait > 0:
            time.sleep(wait)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=_ua()), timeout=timeout) as res:
                return json.load(res)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code in (429, 503) and attempt < retries:
                asked = exc.headers.get("Retry-After", "")
                time.sleep(max(min(attempt + 1, 5), min(int(asked), 60) if asked.isdigit() else 0))
                continue
            raise SourceUnavailable(f"HTTP {exc.code}; try again in a few minutes") from exc
        except (OSError, ValueError) as exc:  # network down, timeout or a response that is not JSON
            if attempt < 2:
                continue
            raise SourceUnavailable("no response; check your connection") from exc
        finally:
            _last[host] = time.monotonic()


class DeezerGenres:
    """Album genre, found by ISRC. Optional: see "Optional sources" in the README."""
    key, label, cap = "deezer", "Deezer", 80

    def __init__(self):
        self.albums = {}

    def accepts(self, artist):
        return any(row.get("isrc") for row in artist["tracks"])

    def _track_tags(self, isrc):
        track = http_json(f"https://api.deezer.com/track/isrc:{isrc}", 0.12) or {}
        if track.get("error", {}).get("code") == 4:
            raise SourceUnavailable("quota exceeded")
        album_id = (track.get("album") or {}).get("id")
        if not album_id:
            return []
        if album_id not in self.albums:
            data = http_json(f"https://api.deezer.com/album/{album_id}", 0.12) or {}
            self.albums[album_id] = [(g["name"], 1.0) for g in (data.get("genres") or {}).get("data", [])
                                     if g.get("name")]
        return self.albums[album_id]

    def lookup(self, artists):
        for artist in artists:
            merged = []
            for isrc in [r["isrc"] for r in artist["tracks"] if r.get("isrc")][:3]:
                merged += self._track_tags(isrc)
                if classify_tags(merged):
                    break
            yield artist["key"], merged


class ItunesGenres:
    """Main genre of the artist on iTunes. Optional: see "Optional sources" in the README."""
    key, label, cap = "itunes", "iTunes", 70

    def accepts(self, artist):
        return artist["primary"]

    def lookup(self, artists):
        for artist in artists:
            query = urllib.parse.urlencode({"term": artist["name"], "entity": "musicArtist", "limit": 5})
            data = http_json(f"https://itunes.apple.com/search?{query}", 3.0) or {}
            yield artist["key"], next(
                ([(item["primaryGenreName"], 1.0)] for item in data.get("results", [])
                 if normalize(item.get("artistName", "")) == normalize(artist["name"])
                 and item.get("primaryGenreName")), [])


def optional_sources():
    """Sources turned on by hand with GENRER_EXTRA_SOURCES="deezer,itunes"."""
    enabled = {s.strip().lower() for s in os.getenv("GENRER_EXTRA_SOURCES", "").split(",")}
    return [source() for source in (DeezerGenres, ItunesGenres) if source.key in enabled]
