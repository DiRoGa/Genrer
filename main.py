"""Genrer: analiza playlists de Spotify y crea mezclas por género."""

import os
import re
from urllib.parse import urlparse

import altair as alt
import pandas as pd
import spotipy
import streamlit as st
from dotenv import load_dotenv
from spotipy.oauth2 import SpotifyOAuth

load_dotenv()

SCOPES = "playlist-modify-private playlist-modify-public"
GENRES = [
    "Hip-Hop", "Electrónica", "Pop", "Rock", "Clásica", "Jazz", "Latina",
    "R&B / Soul", "Country", "Folk", "Reggae", "Blues", "Otros", "Sin clasificar",
]
GENRE_KEYWORDS = {
    "Hip-Hop": ("hip hop", "hip-hop", "rap", "trap", "drill", "grime"),
    "Electrónica": ("electronic", "house", "techno", "edm", "dubstep", "trance", "ambient", "synthwave"),
    "Pop": ("pop", "k-pop", "j-pop"),
    "Rock": ("rock", "punk", "metal", "grunge", "emo"),
    "Clásica": ("classical", "baroque", "opera", "symphonic"),
    "Jazz": ("jazz", "bebop", "swing"),
    "Latina": ("latin", "reggaeton", "salsa", "bachata", "cumbia", "tango"),
    "R&B / Soul": ("r&b", "soul", "funk", "motown"),
    "Country": ("country", "bluegrass", "americana"),
    "Folk": ("folk", "celtic"),
    "Reggae": ("reggae", "dancehall", "ska", "dub"),
    "Blues": ("blues",),
    "Otros": ("soundtrack", "musical", "experimental"),
}


def get_playlist_id(value):
    """Accept a Spotify playlist URL, URI, or ID and return its ID."""
    value = value.strip()
    if value.startswith("spotify:"):
        value = value.split(":")[-1]
    elif "spotify.com" in value:
        parts = urlparse(value).path.strip("/").split("/")
        if len(parts) >= 2 and parts[-2] == "playlist":
            value = parts[-1]

    playlist_id = value.split("?")[0]
    if not re.fullmatch(r"[A-Za-z0-9]+", playlist_id):
        raise ValueError(f"URL o ID de playlist no válido: {value}")
    return playlist_id


@st.cache_data(ttl=300, show_spinner=False)
def fetch_tracks(_spotify, playlist_ids):
    """Fetch playlist metadata and tracks, preserving first occurrence of duplicates."""
    tracks_by_uri = {}
    for playlist_id in playlist_ids:
        playlist = _spotify.playlist(playlist_id, fields="id,name,tracks.total")
        page = _spotify.playlist_items(
            playlist_id, limit=100, additional_types=("track",)
        )
        while page:
            for item in page.get("items", []):
                track = item.get("track") or {}
                uri = track.get("uri")
                if not uri or track.get("is_local") or uri in tracks_by_uri:
                    continue
                tracks_by_uri[uri] = {
                    "uri": uri,
                    "Canción": track.get("name", "Sin título"),
                    "Artistas": ", ".join(
                        artist.get("name", "") for artist in track.get("artists", [])
                    ),
                    "Duración (min)": (track.get("duration_ms") or 0) / 60000,
                    "Popularidad": track.get("popularity"),
                    "Año": (track.get("album", {}).get("release_date") or "")[:4],
                    "Fuente": playlist.get("name", playlist_id),
                }
            page = _spotify.next(page) if page.get("next") else None
    return list(tracks_by_uri.values())


def classify_track(title, artists, source):
    """Make a transparent, rough guess from track and source text."""
    text = f"{title} {artists} {source}".casefold()
    for genre, keywords in GENRE_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return genre
    return "Sin clasificar"


def connect_spotify():
    """Authenticate through Spotify and return an API client and user profile."""
    env_names = (
        "SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET", "SPOTIPY_REDIRECT_URI"
    )
    client_id, client_secret, redirect_uri = (os.getenv(name) for name in env_names)
    if not all((client_id, client_secret, redirect_uri)):
        st.error("Configura SPOTIPY_CLIENT_ID, SPOTIPY_CLIENT_SECRET y SPOTIPY_REDIRECT_URI en .env.")
        st.stop()

    auth = SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope=SCOPES,
        cache_path=None,
    )
    token = st.session_state.get("spotify_token")
    if token and auth.is_token_expired(token):
        refresh_token = token.get("refresh_token")
        token = auth.refresh_access_token(refresh_token) if refresh_token else None

    if not token:
        st.markdown("### Conecta tu cuenta")
        st.write("Autoriza Genrer para crear playlists públicas o privadas. No pedimos acceso a tu contraseña.")
        st.link_button("Continuar con Spotify", auth.get_authorize_url(), type="primary")
        query = st.query_params
        error = query.get("error")
        code = query.get("code")
        if error:
            st.error("Spotify no concedió el acceso. Puedes volver a intentarlo con el botón.")
            st.query_params.clear()
        elif code:
            try:
                token = auth.get_access_token(code, as_dict=True, check_cache=False)
                st.session_state.spotify_token = token
                st.query_params.clear()
                st.rerun()
            except Exception as exc:
                st.error(f"No se pudo completar la autorización: {exc}")
        st.stop()

    st.session_state.spotify_token = token
    spotify = spotipy.Spotify(auth=token["access_token"])
    try:
        user = spotify.current_user()
    except Exception:
        st.session_state.pop("spotify_token", None)
        st.rerun()
    with st.sidebar:
        st.caption(f"Conectado como **{user.get('display_name') or user['id']}**")
        if st.button("Desconectar Spotify"):
            st.session_state.pop("spotify_token", None)
            st.rerun()
    return spotify, user


def render_analysis(spotify, user):
    """Render analysis, editable genre assignments, and playlist creation controls."""
    rows = st.session_state.get("tracks", [])
    if not rows:
        return

    st.info(
        "Spotify ya no ofrece datos de género de artista de forma fiable para este uso. "
        "La clasificación inicial es heurística y editable; revisa las asignaciones antes de crear la playlist."
    )
    labels = st.session_state.setdefault("labels", {})
    for row in rows:
        labels.setdefault(
            row["uri"], classify_track(row["Canción"], row["Artistas"], row["Fuente"])
        )

    frame = pd.DataFrame(rows)
    frame["Género"] = [labels[row["uri"]] for row in rows]
    st.subheader("Resumen de las playlists de origen")
    columns = st.columns(4)
    columns[0].metric("Canciones únicas", len(frame))
    artist_names = {
        artist.strip()
        for artists in frame["Artistas"]
        for artist in artists.split(",")
        if artist.strip()
    }
    columns[1].metric("Artistas", len(artist_names))
    columns[2].metric("Duración", f"{frame['Duración (min)'].sum():.0f} min")
    columns[3].metric("Fuentes", frame["Fuente"].nunique())

    st.subheader("Estadísticas por género")
    stats = frame.groupby("Género").agg(
        Canciones=("uri", "count"),
        **{
            "Popularidad media": ("Popularidad", "mean"),
            "Duración media (min)": ("Duración (min)", "mean"),
        },
    ).reset_index()
    st.dataframe(stats, hide_index=True, use_container_width=True)
    chart = alt.Chart(stats).mark_bar().encode(
        x=alt.X("Género:N", sort="-y"),
        y=alt.Y("Canciones:Q"),
        tooltip=["Género", "Canciones"],
    ).properties(height=240)
    st.altair_chart(chart, use_container_width=True)

    st.subheader("Revisa la clasificación")
    edited = st.data_editor(
        frame[["Canción", "Artistas", "Fuente", "Género"]],
        hide_index=True,
        column_config={
            "Género": st.column_config.SelectboxColumn(options=GENRES)
        },
        use_container_width=True,
        key="track_editor",
    )
    labels.update({row["uri"]: genre for row, genre in zip(rows, edited["Género"])})

    with st.form("create_playlist"):
        available_genres = sorted(set(edited["Género"]))
        selected_genres = st.multiselect(
            "Géneros para la nueva playlist",
            available_genres,
            default=[g for g in available_genres if g != "Sin clasificar"],
        )
        default_name = " + ".join(selected_genres)[:100] or "Genrer mix"
        name = st.text_input("Nombre de playlist", default_name)
        public = st.checkbox("Hacer pública", value=False)
        create = st.form_submit_button("Crear playlist seleccionada")

    if create:
        uris = list(dict.fromkeys(
            row["uri"]
            for row, genre in zip(rows, edited["Género"])
            if genre in selected_genres
        ))
        if not uris:
            st.warning("Selecciona al menos un género con canciones.")
            return
        playlist = spotify.user_playlist_create(
            user=user["id"],
            name=name,
            public=public,
            description="Creada con Genrer a partir de playlists de referencia",
        )
        for start in range(0, len(uris), 100):
            spotify.playlist_add_items(playlist["id"], uris[start:start + 100])
        st.success("Playlist creada.")
        st.markdown(f"[Abrir en Spotify]({playlist['external_urls']['spotify']})")


def main():
    st.set_page_config(page_title="Genrer", page_icon="🎵", layout="wide")
    st.title("🎧 Genrer")
    st.caption("Convierte playlists de referencia en nuevas playlists organizadas por género.")
    spotify, user = connect_spotify()

    with st.form("source_playlists"):
        sources = st.text_area("Playlists de origen (una URL o ID por línea)")
        analyze = st.form_submit_button("Analizar playlists")

    if analyze:
        try:
            playlist_ids = list(dict.fromkeys(
                get_playlist_id(value)
                for value in sources.splitlines()
                if value.strip()
            ))
            if not playlist_ids:
                st.warning("Añade al menos una playlist.")
            else:
                st.session_state.tracks = fetch_tracks(spotify, tuple(playlist_ids))
                st.session_state.labels = {}
                if not st.session_state.tracks:
                    st.warning("No se encontraron canciones disponibles en esas playlists.")
        except Exception as exc:
            st.error(f"No se pudieron leer las playlists: {exc}")

    try:
        render_analysis(spotify, user)
    except Exception as exc:
        st.error(f"No se pudo completar la operación: {exc}")


if __name__ == "__main__":
    main()
