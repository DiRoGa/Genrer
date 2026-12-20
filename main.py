"""Genrer: curate Spotify playlists by reviewing inferred genres."""

import inspect
import math
import os
from collections import Counter

import altair as alt
import pandas as pd
import spotipy
import streamlit as st
from dotenv import load_dotenv
from spotipy.oauth2 import SpotifyOAuth

from genre_pipeline import LABELS, QUICK, SLOW, assign, new_state, resolve, row_artists
from genre_service import GENRES, UNCLASSIFIED
from spotify_service import SCOPES, create_playlist, fetch_playlists, parse_playlist_id

load_dotenv()

# Streamlit recent versions replaced **STRETCH with width="stretch".
STRETCH = ({"width": "stretch"} if "width" in inspect.signature(st.button).parameters
           else {"use_container_width": True})


# ───────────────────────── Login ─────────────────────────

def connect_spotify():
    """Complete Spotify OAuth and return an API client and profile."""
    keys = ("SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET", "SPOTIPY_REDIRECT_URI")
    client_id, secret, redirect_uri = (os.getenv(key) for key in keys)
    if not all((client_id, secret, redirect_uri)):
        st.error("Falta configurar SPOTIPY_CLIENT_ID, SPOTIPY_CLIENT_SECRET o SPOTIPY_REDIRECT_URI.")
        st.stop()

    auth = SpotifyOAuth(client_id=client_id, client_secret=secret,
                        redirect_uri=redirect_uri, scope=SCOPES, cache_path=None)
    token = st.session_state.get("spotify_token")
    if token and auth.is_token_expired(token):
        token = auth.refresh_access_token(token["refresh_token"]) if token.get("refresh_token") else None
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
                           help="Genrer solo solicita permiso para crear playlists. Spotify gestiona tu contraseña; la app nunca la ve.")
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
    sp = spotipy.Spotify(auth=token["access_token"])
    try:
        user = sp.current_user()
    except Exception:
        st.session_state.pop("spotify_token", None)
        st.rerun()
    return sp, user


def render_sidebar(user):
    with st.sidebar:
        st.caption(f"Conectado como **{user.get('display_name') or user['id']}**")
        if st.session_state.get("tracks") and st.button("Analizar otras playlists", **STRETCH):
            for key in ("tracks", "sources", "genre_pills"):
                st.session_state.pop(key, None)
            st.rerun()
        if st.button("Desconectar", **STRETCH):
            st.session_state.pop("spotify_token", None)
            st.rerun()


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


def analyze_sources(sp, text):
    ids = list(dict.fromkeys(parse_playlist_id(line) for line in text.splitlines() if line.strip()))
    if not ids:
        st.warning("Añade al menos una URL o ID de playlist.")
        return False
    progress = st.progress(0, text="Leyendo playlists…")
    rows, sources = fetch_playlists(sp, ids, lambda f: progress.progress(f * 0.3, text="Leyendo playlists…"))
    state = new_state()
    resolve(sp, rows, state, QUICK, lambda f, t: progress.progress(0.3 + 0.7 * f, text=t))
    progress.empty()
    st.session_state.update(tracks=rows, sources=sources, genre_state=state, manual=set(), labels={},
                            confidence={}, evidence={}, tags={}, origin={}, lookup_summary=None,
                            editor_version=0)
    st.session_state.pop("genre_pills", None)
    apply_assignments(rows)
    return True


def render_input(sp):
    _, middle, _ = st.columns([1, 2, 1])
    with middle:
        st.markdown("#### Elige tus playlists")
        with st.form("source_playlists"):
            text = st.text_area("Playlists de referencia", placeholder="https://open.spotify.com/playlist/…",
                                help="Pega una URL o ID de playlist de Spotify por línea. Se analizan todas juntas y se eliminan las canciones repetidas.")
            analyze = st.form_submit_button("Analizar playlists", type="primary", **STRETCH)
        if not analyze:
            return
        try:
            if analyze_sources(sp, text):
                st.rerun()
        except spotipy.SpotifyException as exc:
            if exc.http_status == 429:
                st.error(f"Límite de Spotify; inténtalo en {exc.headers.get('Retry-After', 'unos')} segundos.")
            elif exc.http_status in (401, 403, 404):
                st.error("No se pudo acceder a una playlist. Comprueba que sea válida y visible para tu cuenta.")
            else:
                st.error(f"Error de Spotify ({exc.http_status}): {exc.msg}")
        except ValueError as exc:
            st.error(str(exc))
        except Exception as exc:
            st.error(f"No se pudieron analizar las playlists: {exc}")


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
    for source in QUICK + SLOW:
        if source in state["unavailable"]:
            status = "⚠️ Límite alcanzado"
        elif consulted[source]:
            status = "✅ Consultada"
        else:
            status = "⏳ Sin consultar"
        table.append({"Fuente": LABELS[source], "Estado": status, "Artistas consultados": consulted[source],
                      "Canciones con género": int(provided.get(LABELS[source], 0))})
    with st.sidebar.expander("Estado de las fuentes"):
        st.caption("De dónde sale el género de tus canciones",
                   help="Cada fuente se consulta por artista, solo para los que aún no tienen género. "
                        "Los resultados se guardan en el archivo .genre_cache.json (los positivos 90 días, "
                        "los vacíos 7), así que repetir un análisis es mucho más rápido.")
        st.dataframe(pd.DataFrame(table), hide_index=True)
        for source, reason in state["unavailable"].items():
            st.caption(f"⚠️ {LABELS[source]}: {reason}")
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
        minutes = max(1, math.ceil(artists * 6.5 / 60))
        left, right = st.columns([3, 1.4], vertical_alignment="center")
        left.markdown(f"**{len(pending)} canciones** sin género", help=(
            "Ninguna fuente rápida (Spotify) ha devuelto datos para estos artistas. "
            "Mientras no se encuentren, aparecen como «Sin clasificar»."))
        if right.button("🔎 Buscar géneros que faltan", **STRETCH, help=(
                f"Consulta Deezer (por ISRC), iTunes y MusicBrainz para {artists} artistas. "
                f"Puede tardar hasta ~{minutes} min porque cada servicio limita su ritmo. "
                "Lo ya consultado queda en caché, así que puedes repetirlo o reanudarlo sin perder progreso.")):
            before = len(pending)
            progress = st.progress(0, text="Consultando fuentes…")
            resolve(sp, rows, ss.genre_state, SLOW, lambda f, t: progress.progress(min(f, 1.0), text=t))
            progress.empty()
            apply_assignments(rows)
            left_now = len(pending_rows(rows))
            ss.lookup_summary = f"{before - left_now} canciones nuevas clasificadas · {left_now} siguen sin datos."
            ss.editor_version += 1  # nuevo editor: no puede pisar las etiquetas recién obtenidas
            st.rerun()
    if ss.get("lookup_summary"):
        st.success(ss.lookup_summary)

    stats = frame.groupby("Género").agg(Canciones=("uri", "count"), **{
        "Popularidad media": ("Popularidad", "mean"),
        "Duración media (min)": ("Duración (min)", "mean")}).reset_index()
    st.altair_chart(alt.Chart(stats).mark_bar().encode(
        x=alt.X("Género:N", sort="-y", title=None, axis=alt.Axis(labelAngle=-30)),
        y=alt.Y("Canciones:Q", title=None), tooltip=["Género", "Canciones"]), **STRETCH)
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
        visible = visible[visible["Canción"].str.contains(search, case=False, na=False)
                          | visible["Artistas"].str.contains(search, case=False, na=False)]
    if genre != "Todos los géneros":
        visible = visible[visible["Género"] == genre]
    if only_unclassified:
        visible = visible[visible["Género"] == UNCLASSIFIED]

    columns = ["uri", "Canción", "Artistas", "Género", "Fiabilidad"]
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
            "Género": st.column_config.SelectboxColumn(options=GENRES, required=True,
                                                      help="Editable. Tus correcciones se conservan aunque busques más géneros."),
            "Fiabilidad": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d",
                help="Confianza en el género según su origen: Spotify y MusicBrainz hasta 95, Deezer 80, iTunes 70, pista por el nombre de la playlist 20 y corrección manual 100."),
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


PILLS_HELP = ("Se añaden a la nueva playlist las canciones de los géneros marcados; el número es cuántas hay de cada uno. "
              "«Sin clasificar» está desmarcado por defecto. Los duplicados se eliminan.")


def render_create_tab(sp, user, rows, frame):
    ss = st.session_state
    counts = frame["Género"].value_counts()
    options = [g for g in GENRES if g in counts.index]
    if "genre_pills" not in ss:
        ss.genre_pills = [g for g in options if g != UNCLASSIFIED]
    else:
        ss.genre_pills = [g for g in ss.genre_pills if g in options]
    picker = getattr(st, "pills", None)
    fmt = lambda g: f"{g} · {counts[g]}"
    if picker:
        selected = picker("Géneros incluidos", options, selection_mode="multi", key="genre_pills",
                          format_func=fmt, help=PILLS_HELP) or []
    else:
        selected = st.multiselect("Géneros incluidos", options, key="genre_pills",
                                  format_func=fmt, help=PILLS_HELP)
    selected_rows = [row for row in rows if ss.labels[row["uri"]] in selected]
    selected_uris = list(dict.fromkeys(row["uri"] for row in selected_rows))
    minutes = sum(row["Duración (min)"] for row in selected_rows)
    st.info(f"**{len(selected_uris)} canciones** · {minutes:.0f} min")
    with st.form("create_playlist", border=False):
        name_col, public_col = st.columns([3, 1], vertical_alignment="bottom")
        name = name_col.text_input("Nombre", " + ".join(selected)[:100] or "Genrer mix")
        public = public_col.checkbox("Pública", value=False, help="Si no la marcas, la playlist será privada y solo tú la verás.")
        create = st.form_submit_button("Crear playlist en Spotify", type="primary",
                                       disabled=not selected_uris, **STRETCH)
    if create:
        try:
            playlist = create_playlist(sp, user["id"], name, public, selected_uris,
                                       "Creada con Genrer a partir de playlists de referencia")
            st.success("Playlist creada.")
            st.markdown(f"[Abrir en Spotify]({playlist['external_urls']['spotify']})")
        except spotipy.SpotifyException as exc:
            if exc.http_status == 429:
                st.error(f"Spotify ha limitado temporalmente las solicitudes. Reintenta en {exc.headers.get('Retry-After', 'unos')} segundos.")
            elif exc.http_status in (401, 403):
                st.error("Spotify rechazó el acceso. Desconecta y vuelve a conectar tu cuenta; comprueba también que tu usuario está permitido en modo de desarrollo.")
            else:
                st.error(f"Spotify no pudo crear la playlist ({exc.http_status}). {exc.msg}")


def render_review(sp, user):
    rows = st.session_state.get("tracks", [])
    if not rows:
        return
    frame = build_frame(rows)
    names = "\n".join(f"- {s['name']} ({s['total']} canciones)" for s in st.session_state.sources)
    st.caption(f"{len(st.session_state.sources)} playlists · {len(rows)} canciones únicas", help=names)
    render_technical_details(frame)
    summary, tracks, create = st.tabs(["Resumen", "Canciones", "Crear playlist"])
    with summary:
        render_summary_tab(sp, rows, frame)
    with tracks:
        render_tracks_tab(frame)
    with create:
        render_create_tab(sp, user, rows, frame)


def main():
    signed_in = "spotify_token" in st.session_state
    st.set_page_config(page_title="Genrer", page_icon="🎵", layout="wide",
                       initial_sidebar_state="expanded" if signed_in else "collapsed")
    sp, user = connect_spotify()
    render_sidebar(user)
    st.title("🎧 Genrer")
    if not st.session_state.get("tracks"):
        st.caption("Analiza playlists de referencia, ajusta géneros y crea una nueva mezcla.")
        render_input(sp)
    render_review(sp, user)


if __name__ == "__main__":
    main()
