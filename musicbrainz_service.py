"""MusicBrainz: géneros a nivel de ARTISTA (las grabaciones casi nunca llevan etiquetas)."""
import re
import urllib.parse

from genre_service import normalize
from sources_service import http_json

API = "https://musicbrainz.org/ws/2"
GAP = 1.1  # MusicBrainz permite ~1 petición/s


def _get(path, **params):
    url = f"{API}/{path}?" + urllib.parse.urlencode({**params, "fmt": "json"})
    return http_json(url, GAP) or {}


def _esc(text):
    return re.sub(r'([+\-&|!(){}\[\]^"~*?:\\/])', r"\\\1", text)


def find_artist_id(name, isrc=""):
    """MBID del artista. Solo acepta coincidencia exacta de nombre para evitar homónimos."""
    target = normalize(name)
    if isrc:  # el ISRC identifica la grabación y de ahí sale el artista sin ambigüedad
        for rec in _get("recording", query=f"isrc:{isrc}", limit=3).get("recordings", []):
            for credit in rec.get("artist-credit", []):
                artist = credit.get("artist") or {}
                if artist.get("id") and normalize(artist.get("name", "")) == target:
                    return artist["id"]
    for artist in _get("artist", query=f'artist:"{_esc(name)}"', limit=5).get("artists", []):
        if artist.get("score", 0) >= 85 and normalize(artist.get("name", "")) == target:
            return artist["id"]
    return None


def artist_tags(name, isrc="", cache=None):
    key = f"musicbrainz:{normalize(name)}"
    if cache is not None:
        hit, value = cache.get(key)
        if hit:
            return value
    tags = []
    mbid = find_artist_id(name, isrc)
    if mbid:
        data = _get(f"artist/{mbid}", inc="genres tags")
        merged = {}
        for tag in data.get("genres", []) + data.get("tags", []):
            if tag.get("name"):
                merged[tag["name"]] = max(merged.get(tag["name"], 0), int(tag.get("count", 0)))
        tags = [(n, float(max(c, 1))) for n, c in merged.items()]
    if cache is not None:
        cache.set(key, tags)
    return tags
