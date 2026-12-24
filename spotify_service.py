"""Operaciones con la API de Spotify, aisladas de la interfaz y del motor de géneros."""

import re
import time
from urllib.parse import urlparse

import requests
import spotipy

SCOPES = ("playlist-read-private playlist-read-collaborative "
          "playlist-modify-private playlist-modify-public")
MAX_WAIT = 30  # segundos; si Spotify pide esperar más, se avisa en vez de bloquear la app


def make_client(access_token):
    # Con una sesión propia spotipy no aplica sus reintentos, que pueden dormir horas ante un 429.
    return spotipy.Spotify(auth=access_token, requests_session=requests.Session(), requests_timeout=20)


def _call(fn, *args, **kwargs):
    """Llama a la API y reintenta los límites de ritmo cortos (un 429 no llega a ejecutar la operación)."""
    for attempt in range(3):
        try:
            return fn(*args, **kwargs)
        except spotipy.SpotifyException as exc:
            wait = str((exc.headers or {}).get("Retry-After", ""))
            if exc.http_status != 429 or attempt == 2 or not wait.isdigit() or int(wait) > MAX_WAIT:
                raise
            time.sleep(int(wait) + 1)


def parse_playlist_id(value):
    value = value.strip()
    if value.startswith("spotify:"):
        value = value.split(":")[-1]
    elif "spotify.com" in value:
        parts = urlparse(value).path.strip("/").split("/")
        if len(parts) >= 2 and parts[-2] == "playlist":
            value = parts[-1]
    value = value.split("?")[0]
    if not re.fullmatch(r"[A-Za-z0-9]+", value):
        raise ValueError(f"URL o ID de playlist no válido: {value}")
    return value


def list_my_playlists(sp):
    """Playlists del usuario (propias y seguidas), sin las editoriales de Spotify, que la API no deja leer."""
    out, page = [], _call(sp.current_user_playlists, limit=50)
    while page:
        for playlist in page.get("items") or []:
            if playlist and (playlist.get("owner") or {}).get("id") != "spotify":
                out.append({"id": playlist["id"], "name": playlist.get("name") or "Sin nombre"})
        page = _call(sp.next, page) if page.get("next") else None
    return out


def _track_row(track, source_name):
    artists = [a for a in track.get("artists") or [] if a.get("name")]
    album = track.get("album") or {}
    return {"uri": track["uri"], "Canción": track.get("name") or "Sin título",
            "Artistas": ", ".join(a["name"] for a in artists),
            "Artist List": [{"id": a.get("id"), "name": a["name"]} for a in artists],
            "Duración (min)": (track.get("duration_ms") or 0) / 60000,
            "Año": (album.get("release_date") or "")[:4],
            "ISRC": (track.get("external_ids") or {}).get("isrc", ""),
            "Enlace": (track.get("external_urls") or {}).get("spotify", ""),
            "Fuente": source_name}


def fetch_playlists(sp, playlist_ids, progress=None):
    """Lee las playlists completas. Devuelve canciones únicas y un resumen de cada playlist."""
    by_uri, sources = {}, []
    for index, playlist_id in enumerate(playlist_ids):
        name = _call(sp.playlist, playlist_id, fields="id,name").get("name") or playlist_id
        page = _call(sp.playlist_items, playlist_id, limit=100, additional_types=("track",))
        sources.append({"name": name, "total": page.get("total", 0)})
        while page:
            for entry in page.get("items") or []:
                # "item" es el campo actual; "track" es el antiguo, ya obsoleto.
                track = entry.get("item") or entry.get("track") or {}
                uri = track.get("uri") or ""
                if uri.startswith("spotify:track:") and uri not in by_uri:
                    by_uri[uri] = _track_row(track, name)
            page = _call(sp.next, page) if page.get("next") else None
        if progress:
            progress((index + 1) / len(playlist_ids))
    return list(by_uri.values()), sources


def create_playlists(sp, specs, public, description):
    """Crea una playlist por cada {"name", "uris"} y va devolviendo el resultado de cada una.

    Se detiene en el primer error, que se devuelve en "error" junto a lo que sí se llegó a crear.
    """
    for spec in specs:
        result = {"spec": spec, "url": None, "added": 0, "error": None}
        try:
            playlist = _call(sp.current_user_playlist_create, spec["name"], public=public,
                             description=description)
            result["url"] = playlist["external_urls"]["spotify"]
            for start in range(0, len(spec["uris"]), 100):
                chunk = spec["uris"][start:start + 100]
                _call(sp.playlist_add_items, playlist["id"], chunk)
                result["added"] += len(chunk)
        except (spotipy.SpotifyException, requests.RequestException) as exc:
            result["error"] = exc
        yield result
        if result["error"]:
            return


class SpotifyGenres:
    """Géneros de artista según Spotify. Solo viven en la sesión: sus términos no permiten guardarlos."""
    key, label, cap = "spotify", "Spotify", 95

    def __init__(self, sp):
        self.sp = sp

    def accepts(self, artist):
        return bool(artist["id"])

    def lookup(self, artists):
        for start in range(0, len(artists), 50):
            chunk = artists[start:start + 50]
            found = _call(self.sp.artists, [a["id"] for a in chunk]).get("artists") or []
            genres = {a["id"]: a.get("genres") or [] for a in found if a}
            for artist in chunk:
                yield artist["key"], [(g, 1.0) for g in genres.get(artist["id"], [])]
