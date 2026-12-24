"""Genrer: divide una playlist de Spotify en subplaylists por género."""

import inspect
import math
import os
from collections import Counter

import altair as alt
import pandas as pd
import requests
import spotipy
import streamlit as st
from dotenv import load_dotenv
from spotipy.cache_handler import MemoryCacheHandler
from spotipy.oauth2 import SpotifyOAuth

from genre_pipeline import assign, new_state, resolve, row_artists, split_by_genre
from genre_service import GENRES, UNCLASSIFIED
from musicbrainz_service import MusicBrainzGenres
from sources_service import optional_sources
from spotify_service import (SCOPES, SpotifyGenres, create_playlists, fetch_playlists, list_my_playlists,
                             make_client, parse_playlist_id)

load_dotenv()

# Streamlit recent versions replaced use_container_width with width="stretch".
STRETCH = ({"width": "stretch"} if "width" in inspect.signature(st.button).parameters
           else {"use_container_width": True})
PRIVACY_URL = "https://github.com/DiRoGa/Genrer/blob/main/PRIVACY.md"


# ───────────────────────── Login ─────────────────────────

def connect_spotify():
    """Complete Spotify OAuth and return an API client and profile."""
    keys = ("SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET", "SPOTIPY_REDIRECT_URI")
    client_id, secret, redirect_uri = (os.getenv(key) for key in keys)
    if not all((client_id, secret, redirect_uri)):
        st.error("Falta configurar SPOTIPY_CLIENT_ID, SPOTIPY_CLIENT_SECRET o SPOTIPY_REDIRECT_URI. "
                 "El README explica cómo obtenerlas.")
        st.stop()

    auth = SpotifyOAuth(client_id=client_id, client_secret=secret,
                        redirect_uri=redirect_uri, scope=SCOPES,
                        cache_handler=MemoryCacheHandler())  # el token no se escribe en disco
    token = st.session_state.get("spotify_token")
    if token and auth.is_token_expired(token):
        try:
            token = auth.refresh_access_token(token["refresh_token"])
        except Exception:  # permiso revocado o caducado: hay que volver a entrar
            token = None
            st.session_state.clear()
    if not token:
        _, middle, _ = st.columns([1, 1.2, 1])
        with middle:
            st.write("")
            with st.container(border=True):
                st.markdown("## 🎧 Genrer")
                st.write("Crea playlists por género a partir de las tuyas.")
                st.link_button("Continuar con Spotify", auth.get_authorize_url(),
                               type="primary", **STRETCH)
                st.caption("🔒 Acceso seguro con Spotify",
                           help="Genrer pide permiso para leer tus playlists y crear otras nuevas. "
                                "Spotify gestiona tu contraseña; la app nunca la ve.")
                st.caption(f"[Privacidad]({PRIVACY_URL})")
        error, code = st.query_params.get("error"), st.query_params.get("code")
        if error:
            middle.error("No se concedió el acceso. Puedes intentarlo otra vez.")
            st.query_params.clear()
        elif code:
            try:
                st.session_state.spotify_token = auth.get_access_token(code, as_dict=True, check_cache=False)
                st.query_params.clear()
                st.rerun()
            except Exception as exc:
                middle.error(f"No se pudo completar la conexión: {exc}")
        st.stop()

    st.session_state.spotify_token = token
    sp = make_client(token["access_token"])
    if "user" not in st.session_state:  # una sola vez por sesión, no en cada interacción
        try:
            st.session_state.user = sp.current_user()
        except spotipy.SpotifyException as exc:
            st.session_state.clear()
            st.error("Spotify no permite entrar con esta cuenta. Comprueba que esté en User Management, en el "
                     "panel de tu app de Spotify, y que el dueño de la app tenga Premium."
                     if exc.http_status == 403 else spotify_error(exc))
            st.stop()
    return sp, st.session_state.user


def spotify_error(exc):
    """Mensaje comprensible para un error de la API de Spotify."""
    status = getattr(exc, "http_status", None)
    if status == 429:
        wait = (exc.headers or {}).get("Retry-After")
        return "Spotify ha limitado las peticiones. Reinténtalo " + (f"en {wait} segundos." if wait else "más tarde.")
    if status == 401:
        return "La sesión de Spotify ha caducado. Desconecta y vuelve a entrar."
    if status in (403, 404):
        return ("Spotify no da acceso a esa playlist. Comprueba el enlace y que puedas verla con tu cuenta; las "
                "playlists creadas por Spotify no se pueden leer, pero sí una copia hecha por ti.")
    return f"Error de Spotify ({status}): {exc.msg}" if status else f"No se pudo conectar con Spotify: {exc}"


def render_sidebar(user):
    with st.sidebar:
        st.caption(f"Conectado como **{user.get('display_name') or user['id']}**")
        if st.session_state.get("tracks") and st.button("Analizar otras playlists", **STRETCH):
            for key in ("tracks", "sources", "genre_pills", "created"):
                st.session_state.pop(key, None)
            st.rerun()
        if st.button("Desconectar", **STRETCH):
            st.session_state.clear()  # también las canciones y playlists leídas
            st.rerun()
        st.caption("Para retirar el permiso del todo, quita Genrer en "
                   "[tu cuenta de Spotify](https://www.spotify.com/account/apps/).")


def render_credits():
    st.caption("Canciones y playlists: [Spotify](https://open.spotify.com). Géneros: Spotify y "
               "[MusicBrainz](https://musicbrainz.org) "
               "([CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/)).")


def slow_sources():
    """Fuentes externas, que se consultan bajo demanda."""
    return [MusicBrainzGenres()] + optional_sources()


def source_labels():
    return {source.key: source.label for source in [SpotifyGenres(None)] + slow_sources()}


# ───────────────────────── Análisis ─────────────────────────

def apply_assignments(rows):
    """Copy pipeline results into the session, keeping the user's manual corrections."""
    ss = st.session_state
    ss.assigned = assign(rows, ss.genre_state)
    for row in rows:
        uri = row["uri"]
        if uri in ss.manual:
            continue
        item = ss.assigned[uri]
        ss.labels[uri], ss.confidence[uri] = item["label"], item["confidence"]
        ss.evidence[uri], ss.tags[uri], ss.origin[uri] = item["evidence"], item["tags"], item["source"]


def analyze_sources(sp, ids):
    progress = st.progress(0, text="Leyendo playlists…")
    rows, sources = fetch_playlists(sp, ids, lambda f: progress.progress(f * 0.5, text="Leyendo playlists…"))
    if not rows:
        progress.empty()
        st.warning("No hay canciones de Spotify en esa selección.")
        return False
    state = new_state()
    resolve(rows, state, [SpotifyGenres(sp)], lambda f, t: progress.progress(0.5 + 0.5 * f, text=t))
    progress.empty()
    st.session_state.update(tracks=rows, sources=sources, genre_state=state, manual=set(), labels={},
                            confidence={}, evidence={}, tags={}, origin={}, lookup_summary=None,
                            editor_version=0, created=[])
    st.session_state.pop("genre_pills", None)
    apply_assignments(rows)
    return True


def render_input(sp):
    ss = st.session_state
    _, middle, _ = st.columns([1, 2, 1])
    with middle:
        st.markdown("#### Elige la playlist principal")
        if "my_playlists" not in ss:
            try:
                ss.my_playlists = list_my_playlists(sp)
            except Exception as exc:
                st.warning(f"No se han podido cargar tus playlists; puedes pegar un enlace. {spotify_error(exc)}")
        mine = {p["id"]: p["name"] for p in ss.get("my_playlists", [])}
        with st.form("source_playlists"):
            chosen = st.multiselect("Tus playlists", list(mine), format_func=mine.get, placeholder="Elige una o varias",
                                    help="Si eliges varias se analizan juntas y se eliminan las canciones repetidas.")
            text = st.text_area("O pega enlaces", placeholder="https://open.spotify.com/playlist/…",
                                help="Una URL o ID de playlist de Spotify por línea.", height=80)
            analyze = st.form_submit_button("Analizar", type="primary", **STRETCH)
        if not analyze:
            return
        try:
            ids = list(dict.fromkeys(chosen + [parse_playlist_id(x) for x in text.splitlines() if x.strip()]))
        except ValueError as exc:
            st.error(str(exc))
            return
        if not ids:
            st.warning("Elige una playlist o pega un enlace.")
            return
        try:
            ready = analyze_sources(sp, ids)
        except (spotipy.SpotifyException, requests.RequestException) as exc:
            st.error(spotify_error(exc))
            return
        if ready:
            st.rerun()


# ───────────────────────── Revisión ─────────────────────────

def build_frame(rows):
    ss = st.session_state
    frame = pd.DataFrame(rows)
    frame["Género"] = [ss.labels[row["uri"]] for row in rows]
    frame["Indicio"] = [ss.evidence.get(row["uri"], "") for row in rows]
    frame["Fiabilidad"] = [ss.confidence.get(row["uri"], 0) for row in rows]
    frame["Etiquetas"] = [ss.tags.get(row["uri"], "") for row in rows]
    frame["Fuente del dato"] = [ss.origin.get(row["uri"], "") for row in rows]
    return frame


def pending_rows(rows):
    ss = st.session_state
    return [row for row in rows if not ss.assigned[row["uri"]]["resolved"] and row["uri"] not in ss.manual]


def render_technical_details(frame):
    """Sidebar: de dónde sale cada género y qué etiquetas no se han reconocido."""
    ss = st.session_state
    state = ss.genre_state
    consulted = Counter(source for sources in state["tried"].values() for source in sources)
    provided = frame["Fuente del dato"].value_counts()
    table = []
    labels = source_labels()
    for source in [SpotifyGenres(None)] + slow_sources():
        if source.key in state["unavailable"]:
            status = "⚠️ No disponible"
        elif consulted[source.key]:
            status = "✅ Consultada"
        else:
            status = "⏳ Sin consultar"
        table.append({"Fuente": source.label, "Estado": status, "Artistas consultados": consulted[source.key],
                      "Canciones con género": int(provided.get(source.label, 0))})
    with st.sidebar.expander("Estado de las fuentes"):
        st.caption("De dónde sale el género de tus canciones",
                   help="Cada fuente se consulta por artista, solo para los que aún no tienen género. "
                        "Los datos de MusicBrainz se guardan en este equipo, así que repetir un análisis es más "
                        "rápido. Los de Spotify solo duran lo que dura la sesión.")
        st.dataframe(pd.DataFrame(table), hide_index=True)
        for source, reason in state["unavailable"].items():
            st.caption(f"⚠️ {labels[source]}: {reason}")
        unmapped = state["unmapped"].most_common(15)
        if unmapped:
            st.caption("Etiquetas sin categoría",
                       help="Etiquetas que las fuentes devolvieron pero no encajan en ningún género de Genrer. "
                            "Si alguna debería contar (por ejemplo «k-rap»), añádela a FAMILIES en genre_service.py.")
            st.dataframe(pd.DataFrame(unmapped, columns=["Etiqueta", "Veces"]), hide_index=True)


def render_summary_tab(sp, rows, frame):
    ss = st.session_state
    pending = pending_rows(rows)
    cols = st.columns(3)
    cols[0].metric("Canciones", len(frame), help="Canciones únicas de todas las playlists analizadas.")
    cols[1].metric("Artistas", len({a["name"] for row in rows for a in row.get("Artist List", [])}),
                   help="Cada artista se consulta una sola vez y su género se aplica a todas sus canciones.")
    cols[2].metric("Duración", f"{frame['Duración (min)'].sum():.0f} min")

    done = len(rows) - len(pending)
    st.progress(done / len(rows), text=f"{done / len(rows):.0%} clasificadas ({done} de {len(rows)})")
    if pending:
        artists = len({row_artists(row)[0]["key"] for row in pending if row_artists(row)})
        minutes = max(1, math.ceil(artists * 0.6 / 60))
        left, right = st.columns([3, 1.4], vertical_alignment="center")
        left.markdown(f"**{len(pending)} canciones** sin género", help=(
            "Las fuentes consultadas no tienen datos de estos artistas. Aparecen como «Sin clasificar», "
            "salvo que el nombre de la playlist ya indique un género."))
        if right.button("🔎 Buscar géneros", **STRETCH, help=(
                f"Consulta MusicBrainz para {artists} artistas. Suele tardar ~{minutes} min porque limita el "
                "ritmo de peticiones. Si se interrumpe, puedes repetirlo sin perder lo ya encontrado.")):
            before = len(pending)
            progress = st.progress(0, text="Consultando fuentes…")
            resolve(rows, ss.genre_state, slow_sources(), lambda f, t: progress.progress(min(f, 1.0), text=t))
            progress.empty()
            apply_assignments(rows)
            left_now = len(pending_rows(rows))
            ss.lookup_summary = f"{before - left_now} canciones nuevas clasificadas · {left_now} siguen sin datos."
            ss.editor_version += 1  # nuevo editor: no puede pisar las etiquetas recién obtenidas
            st.rerun()
    if ss.get("lookup_summary"):
        st.success(ss.lookup_summary)
    for source, reason in ss.genre_state["unavailable"].items():
        st.warning(f"{source_labels()[source]} no está disponible: {reason}")

    stats = frame.groupby("Género").agg(Canciones=("uri", "count"), **{
        "Duración media (min)": ("Duración (min)", "mean")}).reset_index()
    st.markdown("##### Canciones por género")  # también separa el botón de la barra del gráfico
    st.altair_chart(alt.Chart(stats).mark_bar().encode(
        y=alt.Y("Género:N", sort="-x", title=None, axis=alt.Axis(labelLimit=200)),
        x=alt.X("Canciones:Q", title=None, axis=alt.Axis(tickMinStep=1, format="d")), tooltip=["Género", "Canciones"]), **STRETCH)
    with st.expander("Ver estadísticas por género"):
        st.dataframe(stats, hide_index=True, **STRETCH)


def render_tracks_tab(frame):
    ss = st.session_state
    search_col, genre_col, toggles = st.columns([2, 1.5, 1.5], vertical_alignment="bottom")
    search = search_col.text_input("Buscar", placeholder="Canción o artista", label_visibility="collapsed")
    genre = genre_col.selectbox("Género", ["Todos los géneros"] + sorted(frame["Género"].unique()),
                                label_visibility="collapsed")
    only_unclassified = toggles.toggle("Solo sin clasificar", help="Muestra únicamente las canciones a las que ninguna fuente ha podido asignar género.")
    detail = toggles.toggle("Ver detalle", help="Añade las columnas Fuente, Año, Etiquetas (las originales de la fuente) e Indicio (qué etiqueta decidió el género).")

    visible = frame
    if search:
        visible = visible[visible["Canción"].str.contains(search, case=False, na=False, regex=False)
                          | visible["Artistas"].str.contains(search, case=False, na=False, regex=False)]
    if genre != "Todos los géneros":
        visible = visible[visible["Género"] == genre]
    if only_unclassified:
        visible = visible[visible["Género"] == UNCLASSIFIED]

    columns = ["uri", "Canción", "Artistas", "Género", "Fiabilidad", "Enlace"]
    if detail:
        columns += ["Fuente", "Año", "Etiquetas", "Indicio"]
    shown = visible[columns]
    # La clave incluye filtros y versión: un editor nuevo por vista evita que sus cambios (por posición
    # de fila) se apliquen a otras filas cuando la vista se reordena tras una corrección.
    key = f"track_editor_{ss.editor_version}_{search}_{genre}_{only_unclassified}_{detail}"
    edited = st.data_editor(
        shown, hide_index=True, key=key, **STRETCH,
        column_config={
            "uri": None,
            "Enlace": st.column_config.LinkColumn("Spotify", display_text="Abrir"),
            "Género": st.column_config.SelectboxColumn(options=GENRES, required=True,
                                                      help="Editable. Tus correcciones se conservan aunque busques más géneros."),
            "Fiabilidad": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d",
                help="Confianza en el género según su origen: Spotify y MusicBrainz hasta 95, pista por el nombre de la playlist 20 y corrección manual 100."),
        },
        disabled=[c for c in columns if c != "Género"],
    )
    changed = False
    for uri, new_genre in zip(edited["uri"], edited["Género"]):
        if new_genre != ss.labels.get(uri):  # corrección manual: no la pisan futuras búsquedas
            ss.labels[uri], ss.confidence[uri], ss.evidence[uri] = new_genre, 100, "Corrección manual"
            ss.manual.add(uri)
            changed = True
    if changed:
        ss.editor_version += 1
        st.rerun()
    st.caption(f"{len(visible)} de {len(frame)} canciones")


PILLS_HELP = ("Géneros que se incluyen; el número es cuántas canciones hay de cada uno. "
              "«Sin clasificar» está desmarcado por defecto.")
SPLIT, MIX = "Una playlist por género", "Una sola mezcla"


def render_create_tab(sp, rows):
    ss = st.session_state
    groups = split_by_genre(rows, ss.labels)
    options = list(groups)
    # Conserva lo que el usuario haya desmarcado y marca los géneros que aparecen tras una búsqueda.
    seen = ss.get("seen_genres", set()) if "genre_pills" in ss else set()
    ss.genre_pills = [g for g in options if g in ss.get("genre_pills", [])
                      or (g not in seen and g != UNCLASSIFIED)]
    ss.seen_genres = set(options)
    mode = st.radio("Qué crear", [SPLIT, MIX], horizontal=True)
    selected = st.pills("Géneros incluidos", options, selection_mode="multi", key="genre_pills",
                        format_func=lambda g: f"{g} · {len(groups[g])}", help=PILLS_HELP) or []
    selected = [g for g in options if g in selected]  # orden estable, no el de los clics
    main_name = ss.sources[0]["name"] if len(ss.sources) == 1 else "Genrer"

    with st.form("create_playlist", border=False):
        if mode == SPLIT:
            table = pd.DataFrame([{"Género": g, "Nombre": f"{main_name} · {g}"[:100], "Canciones": len(groups[g])}
                                  for g in selected], columns=["Género", "Nombre", "Canciones"])
            edited = st.data_editor(table, hide_index=True, key=f"names_{'_'.join(selected)}", **STRETCH,
                                    disabled=["Género", "Canciones"],
                                    column_config={"Nombre": st.column_config.TextColumn(
                                        required=True, max_chars=100, help="Haz doble clic para cambiarlo.")})
            specs = [{"name": name, "uris": groups[g]} for g, name in zip(edited["Género"], edited["Nombre"])]
        else:
            name = st.text_input("Nombre", (" + ".join(selected) or "Genrer mix")[:100], max_chars=100)
            chosen = {uri for g in selected for uri in groups[g]}
            specs = [{"name": name.strip() or "Genrer mix",
                      "uris": [row["uri"] for row in rows if row["uri"] in chosen]}] if chosen else []
        public = st.checkbox("Mostrar en mi perfil de Spotify", value=False)
        label = f"Crear {len(specs)} playlists en Spotify" if len(specs) > 1 else "Crear playlist en Spotify"
        create = st.form_submit_button(label, type="primary", disabled=not specs, **STRETCH)
    if create:
        ss.created = []
        progress = st.progress(0, text="Creando playlists…")
        for number, result in enumerate(create_playlists(sp, specs, public, "Creada con Genrer"), 1):
            ss.created.append(result)
            progress.progress(number / len(specs), text=f"{number} de {len(specs)}: {result['spec']['name']}")
        progress.empty()
        ss.created_total = len(specs)
    render_created()


def render_created():
    results = st.session_state.get("created") or []
    if not results:
        return
    error = results[-1]["error"]
    complete = [r for r in results if not r["error"]]
    if error:
        st.error(f"Se han completado {len(complete)} de {st.session_state.created_total} playlists. "
                 + ("Spotify rechazó crear la playlist. Desconecta y vuelve a entrar para renovar el permiso."
                    if getattr(error, "http_status", None) == 403 else spotify_error(error)))
        if results[-1]["url"]:
            st.warning(f"«{results[-1]['spec']['name']}» se creó incompleta, con {results[-1]['added']} de "
                       f"{len(results[-1]['spec']['uris'])} canciones. Bórrala en Spotify antes de repetirla.")
        if complete:
            st.info("Para no duplicar las que ya están, desmarca sus géneros antes de reintentarlo.")
    else:
        st.success("Playlist creada." if len(complete) == 1 else f"{len(complete)} playlists creadas.")
    for result in results:
        if result["url"]:
            st.link_button(f"Abrir «{result['spec']['name']}» ({result['added']})", result["url"])


def render_review(sp):
    rows = st.session_state.get("tracks", [])
    if not rows:
        return
    frame = build_frame(rows)
    names = "\n".join(f"- {s['name']} ({s['total']} canciones)" for s in st.session_state.sources)
    st.caption(f"{len(st.session_state.sources)} {'playlist' if len(st.session_state.sources) == 1 else 'playlists'} · {len(rows)} canciones únicas", help=names)
    render_technical_details(frame)
    summary, tracks, create = st.tabs(["Resumen", "Canciones", "Crear playlist"])
    with summary:
        render_summary_tab(sp, rows, frame)
    with tracks:
        render_tracks_tab(frame)
    with create:
        render_create_tab(sp, rows)


def main():
    signed_in = "spotify_token" in st.session_state
    st.set_page_config(page_title="Genrer", page_icon="🎵", layout="wide",
                       initial_sidebar_state="expanded" if signed_in else "collapsed")
    sp, user = connect_spotify()
    render_sidebar(user)
    st.title("🎧 Genrer")
    if not st.session_state.get("tracks"):
        st.caption("Divide una playlist en subplaylists por género.")
        render_input(sp)
    render_review(sp)
    render_credits()


if __name__ == "__main__":
    main()
