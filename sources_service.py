"""Utilidades HTTP y de caché para fuentes externas, y fuentes opcionales (Deezer, iTunes).

Una fuente de géneros es cualquier objeto con:
  key, label, cap          identificador, nombre visible y fiabilidad máxima
  accepts(artist)          si puede buscar a ese artista
  lookup(artists)          va devolviendo (artist["key"], [(etiqueta, peso), …]); lista vacía = sin datos
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from genre_service import classify_tags, normalize

POS_TTL = 90 * 86400   # resultados con datos
NEG_TTL = 7 * 86400    # "sin datos": se reintenta pasada una semana
_last = {}


def _ua():  # se lee al llamar, para que ya esté cargado el .env
    return {"User-Agent": f"Genrer/1.0 ( {os.getenv('MUSICBRAINZ_CONTACT') or 'local genre curation'} )",
            "Accept": "application/json"}


class SourceUnavailable(Exception):
    """La fuente no responde o rechaza peticiones: se deja de consultar en esta pasada."""


class Cache:
    """Caché JSON en disco. Solo debe usarse con fuentes cuya licencia permite guardar datos."""

    def __init__(self, path):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def get(self, key):
        """Devuelve (encontrado, valor)."""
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
    """GET JSON dejando `gap` segundos entre llamadas al mismo host. None si 404.

    Ante 429/503 espera lo que pida Retry-After (mínimo creciente de 1 a 5 s) y reintenta. Hacen falta
    bastantes intentos: MusicBrainz rechaza peticiones al azar cuando está saturado, sin que sea culpa nuestra.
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
            raise SourceUnavailable(f"HTTP {exc.code}; vuelve a intentarlo en unos minutos") from exc
        except (OSError, ValueError) as exc:  # red caída, tiempo agotado o respuesta que no es JSON
            if attempt < 2:
                continue
            raise SourceUnavailable("no responde; comprueba la conexión") from exc
        finally:
            _last[host] = time.monotonic()


class DeezerGenres:
    """Género del álbum, localizado por ISRC. Opcional: ver «Fuentes opcionales» en el README."""
    key, label, cap = "deezer", "Deezer", 80

    def __init__(self):
        self.albums = {}

    def accepts(self, artist):
        return any(row.get("ISRC") for row in artist["tracks"])

    def _track_tags(self, isrc):
        track = http_json(f"https://api.deezer.com/track/isrc:{isrc}", 0.12) or {}
        if track.get("error", {}).get("code") == 4:
            raise SourceUnavailable("cuota superada")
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
            for isrc in [r["ISRC"] for r in artist["tracks"] if r.get("ISRC")][:3]:
                merged += self._track_tags(isrc)
                if classify_tags(merged):
                    break
            yield artist["key"], merged


class ItunesGenres:
    """Género principal del artista en iTunes. Opcional: ver «Fuentes opcionales» en el README."""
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
    """Fuentes activadas a mano con GENRER_EXTRA_SOURCES="deezer,itunes"."""
    enabled = {s.strip().lower() for s in os.getenv("GENRER_EXTRA_SOURCES", "").split(",")}
    return [source() for source in (DeezerGenres, ItunesGenres) if source.key in enabled]
