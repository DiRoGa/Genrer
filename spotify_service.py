"""Spotify API operations, isolated from the Streamlit interface."""

import re
import time
from urllib.parse import urlparse

import spotipy

SCOPES = "playlist-modify-private playlist-modify-public"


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


def fetch_playlists(sp, playlist_ids, progress=None):
    """Read playlists with pagination and return tracks plus source summaries."""
    by_uri, sources = {}, []
    for index, playlist_id in enumerate(playlist_ids):
        playlist = sp.playlist(playlist_id, fields="id,name,owner(display_name),tracks.total")
        source_name = playlist.get("name", playlist_id)
        sources.append({"name": source_name, "owner": playlist.get("owner", {}).get("display_name", ""),
                        "total": playlist.get("tracks", {}).get("total", 0)})
        page = sp.playlist_items(playlist_id, limit=100, additional_types=("track",))
        while page:
            for item in page.get("items", []):
                track = item.get("track") or {}
                uri = track.get("uri")
                if not uri or track.get("is_local") or uri in by_uri:
                    continue
                by_uri[uri] = {"uri": uri, "Canción": track.get("name", "Sin título"),
                    "Artistas": ", ".join(a.get("name", "") for a in track.get("artists", [])),
                    "Artist IDs": [a.get("id") for a in track.get("artists", []) if a.get("id")],
                    "Artist List": [{"id": a.get("id"), "name": a.get("name", "")} for a in track.get("artists", [])],
                    "Duración (min)": (track.get("duration_ms") or 0) / 60000,
                    "Popularidad": track.get("popularity"), "Año": (track.get("album", {}).get("release_date") or "")[:4],
                    "ISRC": track.get("external_ids", {}).get("isrc", ""), "Álbum": track.get("album", {}).get("name", ""),
                    "Fuente": source_name}
            page = sp.next(page) if page.get("next") else None
        if progress:
            progress((index + 1) / len(playlist_ids))
    return list(by_uri.values()), sources


def create_playlist(sp, user_id, name, public, uris, description):
    playlist = sp.user_playlist_create(user=user_id, name=name, public=public, description=description)
    for start in range(0, len(uris), 100):
        sp.playlist_add_items(playlist["id"], uris[start:start + 100])
    return playlist
