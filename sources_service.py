"""Fuentes externas de etiquetas de género, con caché persistente y límites de ritmo.

Cada función devuelve una lista de (etiqueta, peso). Lista vacía = consultado sin datos.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from genre_service import normalize

CACHE_FILE = Path(__file__).with_name(".genre_cache.json")
POS_TTL = 90 * 86400   # resultados con etiquetas
NEG_TTL = 7 * 86400    # "sin datos": se reintenta pasada una semana
def _ua():  # se lee al llamar, para que ya esté cargado el .env
    return {"User-Agent": f"Genrer/0.5 ({os.getenv('MUSICBRAINZ_CONTACT', 'local genre curation')})",
            "Accept": "application/json"}
_last = {}


class SourceUnavailable(Exception):
    """La fuente rechaza peticiones (clave inválida, límite, bloqueo): se desactiva en esta pasada."""


class Cache:
    def __init__(self, path=CACHE_FILE):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def get(self, key):
        item = self.data.get(key)
        if not item:
            return False, None
        if time.time() - item["t"] > (POS_TTL if item["v"] else NEG_TTL):
            return False, None
        return True, [(n, w) for n, w in item["v"]]

    def set(self, key, tags):
        self.data[key] = {"t": time.time(), "v": [[n, w] for n, w in tags]}

    def save(self):
        try:
            self.path.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


def http_json(url, gap, headers=None, timeout=15, retries=3):
    """GET JSON respetando `gap` segundos entre llamadas al mismo host. None si 404.

    Ante 429/503 (límite de ritmo) espera (Retry-After o backoff 5/10/20 s) y reintenta;
    si persiste, lanza SourceUnavailable.
    """
    host = urllib.parse.urlparse(url).netloc
    for attempt in range(retries + 1):
        wait = gap - (time.monotonic() - _last.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={**_ua(), **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return json.load(res)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code in (429, 503) and attempt < retries:
                retry_after = exc.headers.get("Retry-After", "")
                time.sleep(min(float(retry_after), 60) if retry_after.isdigit() else 5 * 2 ** attempt)
                continue
            if exc.code in (401, 403, 429, 503):
                raise SourceUnavailable(f"HTTP {exc.code} (límite de peticiones; vuelve a intentarlo en unos minutos)") from exc
            raise
        finally:
            _last[host] = time.monotonic()


def _cached(cache, key, fetch):
    hit, value = cache.get(key)
    if hit:
        return value
    value = fetch()
    cache.set(key, value)
    return value


def spotify_artist_tags(sp, artist_ids, cache):
    """Géneros de artista de Spotify, en lotes de 50. Devuelve {artist_id: tags}."""
    out, todo = {}, []
    for artist_id in dict.fromkeys(artist_ids):
        hit, value = cache.get(f"spotify:{artist_id}")
        if hit:
            out[artist_id] = value
        else:
            todo.append(artist_id)
    for start in range(0, len(todo), 50):
        for artist in sp.artists(todo[start:start + 50]).get("artists") or []:
            if artist:
                tags = [(g, 1.0) for g in artist.get("genres") or []]
                cache.set(f"spotify:{artist['id']}", tags)
                out[artist["id"]] = tags
    return out


def deezer_track_tags(isrc, cache):
    """Género(s) del álbum de una canción localizada por ISRC (sin API key)."""
    def fetch():
        track = http_json(f"https://api.deezer.com/track/isrc:{isrc}", 0.12) or {}
        if track.get("error", {}).get("code") == 4:
            raise SourceUnavailable("cuota de Deezer superada")
        album_id = (track.get("album") or {}).get("id")
        if not album_id:
            return []
        def album():
            data = http_json(f"https://api.deezer.com/album/{album_id}", 0.12) or {}
            return [(g["name"], 1.0) for g in (data.get("genres") or {}).get("data", []) if g.get("name")]
        return _cached(cache, f"deezer:album:{album_id}", album)
    return _cached(cache, f"deezer:isrc:{isrc}", fetch)


def itunes_artist_tags(name, cache):
    def fetch():
        q = urllib.parse.urlencode({"term": name, "entity": "musicArtist", "limit": 5})
        data = http_json(f"https://itunes.apple.com/search?{q}", 3.0) or {}
        for item in data.get("results", []):
            if normalize(item.get("artistName", "")) == normalize(name) and item.get("primaryGenreName"):
                return [(item["primaryGenreName"], 1.0)]
        return []
    return _cached(cache, f"itunes:{normalize(name)}", fetch)
