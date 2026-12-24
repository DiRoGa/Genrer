"""Genrer: split a Spotify playlist into one playlist per genre."""

import math
import os
import re
from collections import Counter
from pathlib import Path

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
from wikidata_service import WikidataGenres

load_dotenv()

PRIVACY = Path(__file__).with_name("PRIVACY.md")
SPLIT, MIX = "One playlist per genre", "One combined playlist"
STYLE = """<style>
[data-testid="stMainBlockContainer"] {max-width: 1080px; padding-top: 3rem;}
/* Keep the create panel in view while scrolling through the genres. */
[data-testid="stColumn"]:has(.st-key-create_panel) {position: sticky; top: 4rem; align-self: flex-start;
    max-height: calc(100vh - 5rem); overflow-y: auto;}
</style>"""


def plural(count, noun):
    return f"{count:,} {noun}" + ("" if count == 1 else "s")


# ───────────────────────── Sign-in ─────────────────────────

def connect_spotify():
    """Complete Spotify OAuth and return an API client and profile."""
    keys = ("SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET", "SPOTIPY_REDIRECT_URI")
    client_id, secret, redirect_uri = (os.getenv(key) for key in keys)
    if not all((client_id, secret, redirect_uri)):
        st.error("Set SPOTIPY_CLIENT_ID, SPOTIPY_CLIENT_SECRET and SPOTIPY_REDIRECT_URI to start. "
                 "The README explains where to find them.")
        st.stop()

    auth = SpotifyOAuth(client_id=client_id, client_secret=secret, redirect_uri=redirect_uri, scope=SCOPES,
                        cache_handler=MemoryCacheHandler())  # never write the token to disk
    token = st.session_state.get("spotify_token")
    if token and auth.is_token_expired(token):
        try:
            token = auth.refresh_access_token(token["refresh_token"])
        except Exception:  # access was revoked or has expired: sign in again
            token = None
            st.session_state.clear()
    if not token:
        render_sign_in(auth)
        st.stop()

    st.session_state.spotify_token = token
    sp = make_client(token["access_token"])
    if "user" not in st.session_state:  # once per session, not on every interaction
        try:
            st.session_state.user = sp.current_user()
        except spotipy.SpotifyException as exc:
            st.session_state.clear()
            st.error("Spotify doesn't allow this account to sign in. Check that it is listed under User Management "
                     "in your Spotify app's dashboard, and that the app's owner has Premium."
                     if exc.http_status == 403 else spotify_error(exc))
            st.stop()
    return sp, st.session_state.user


def render_sign_in(auth):
    _, middle, _ = st.columns([1, 2, 1])
    with middle:
        st.title("🎧 Genrer")
        st.markdown("#### Turn one big playlist into a playlist for every genre")
        st.markdown("1. Pick one of your Spotify playlists.\n"
                    "2. Check the genre of each song.\n"
                    "3. Create the new playlists. The original stays as it is.")
        error, code = st.query_params.get("error"), st.query_params.get("code")
        if code:
            try:
                st.session_state.spotify_token = auth.get_access_token(code, as_dict=True, check_cache=False)
                st.query_params.clear()
                st.rerun()
            except (spotipy.SpotifyOauthError, requests.RequestException) as exc:
                st.query_params.clear()
                st.error(f"Couldn't finish signing in. Try again. ({exc})")
        elif error:
            st.query_params.clear()
            st.error("Spotify access wasn't granted. You can try again.")
        st.link_button("Continue with Spotify", auth.get_authorize_url(), type="primary", width="stretch")
        st.caption("You sign in on Spotify's site, so Genrer never sees your password.")
        with st.expander("Privacy"):
            st.markdown(PRIVACY.read_text(encoding="utf-8").split("\n", 1)[1])


def spotify_error(exc):
    """Readable message for a Spotify API error."""
    status = getattr(exc, "http_status", None)
    if status == 429:
        wait = (exc.headers or {}).get("Retry-After")
        return "Spotify is limiting requests. Try again " + (f"in {wait} seconds." if wait else "later.")
    if status == 401:
        return "Your Spotify session has expired. Disconnect and sign in again."
    if status in (403, 404):
        return ("Spotify won't open that playlist. Check the link and that your account can see it. Playlists made "
                "by Spotify can't be read, but your own copy of one can.")
    return f"Spotify error ({status}): {exc.msg}" if status else f"Couldn't reach Spotify: {exc}"


def render_header(user):
    title, account = st.columns([4, 1], vertical_alignment="center")
    title.markdown("## 🎧 Genrer")
    with account.popover(user.get("display_name") or user["id"], width="stretch"):
        if st.button("Disconnect", width="stretch"):
            st.session_state.clear()  # including the songs and playlists that were read
            st.rerun()
        st.caption("To withdraw access completely, remove Genrer from "
                   "[your Spotify account](https://www.spotify.com/account/apps/).")


def render_credits():
    st.divider()
    st.caption("Songs and playlists from [Spotify](https://open.spotify.com). Genres from Spotify, "
               "[Wikidata](https://www.wikidata.org) and [MusicBrainz](https://musicbrainz.org) "
               "([CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/)).")


# ───────────────────────── Choosing a playlist ─────────────────────────

def slow_sources():
    """Sources that take a while, only queried on demand."""
    return [MusicBrainzGenres()] + optional_sources()


def all_sources(sp=None):
    """Quick sources, queried on every analysis, followed by the slow ones."""
    return [SpotifyGenres(sp), WikidataGenres()] + slow_sources()


def forget_analysis():
    for key in list(st.session_state):
        if key in ("tracks", "sources", "genre_state", "assigned", "manual", "created", "lookup_summary") \
                or key.startswith(("include_", "name_", "songs_")):
            del st.session_state[key]


def analyze(sp, ids):
    progress = st.progress(0, text="Reading songs…")
    rows, sources = fetch_playlists(sp, ids, lambda f: progress.progress(f * 0.5, text="Reading songs…"))
    if not rows:
        progress.empty()
        st.warning("There are no Spotify songs in that selection.")
        return False
    state = new_state()
    resolve(rows, state, [SpotifyGenres(sp), WikidataGenres()], lambda f, t: progress.progress(0.5 + 0.5 * f, text=t))
    progress.empty()
    forget_analysis()
    st.session_state.update(tracks=rows, sources=sources, genre_state=state, manual={}, created=[],
                            songs_version=0)
    return True


def render_input(sp):
    ss = st.session_state
    _, middle, _ = st.columns([1, 3, 1])
    with middle:
        st.markdown("### Choose a playlist to split")
        if "my_playlists" not in ss:
            try:
                with st.spinner("Loading your playlists…"):
                    ss.my_playlists = list_my_playlists(sp)
            except (spotipy.SpotifyException, requests.RequestException) as exc:
                st.warning(f"Couldn't load your playlists, but you can paste a link. {spotify_error(exc)}")
        mine = {p["id"]: p["name"] for p in ss.get("my_playlists", [])}
        with st.form("source_playlists"):
            chosen = st.multiselect("Your playlists", list(mine), format_func=mine.get,
                                    placeholder="Search your playlists",
                                    help="Choose several to analyze them together. Repeated songs count once.")
            text = st.text_area("Or paste links", placeholder="https://open.spotify.com/playlist/…",
                                help="One Spotify playlist link per line.", height=80)
            submitted = st.form_submit_button("Find genres", type="primary", width="stretch")
        if not submitted:
            return
        try:
            ids = list(dict.fromkeys(chosen + [parse_playlist_id(x) for x in text.splitlines() if x.strip()]))
        except ValueError as exc:
            st.error(str(exc))
            return
        if not ids:
            st.warning("Choose a playlist or paste a link.")
            return
        try:
            ready = analyze(sp, ids)
        except (spotipy.SpotifyException, requests.RequestException) as exc:
            st.error(spotify_error(exc))
            return
        if ready:
            st.rerun()


# ───────────────────────── Reviewing and creating ─────────────────────────

def current_labels(rows):
    """Genre of each song: the user's correction if there is one, otherwise the one found."""
    ss = st.session_state
    return {row["uri"]: ss.manual.get(row["uri"], ss.assigned[row["uri"]]["label"]) for row in rows}


def render_missing(rows):
    """Offer to look up the artists that still have no genre."""
    ss = st.session_state

    def pending():
        return [r for r in rows if not ss.assigned[r["uri"]]["resolved"] and r["uri"] not in ss.manual]

    waiting = pending()
    # Artists that were already searched without luck aren't worth another request.
    unsearched = {row_artists(row)[0]["key"] for row in waiting if row_artists(row)}
    unsearched = {key for key in unsearched if any(s.key not in ss.genre_state["tried"].get(key, ())
                                                  for s in slow_sources())}
    if unsearched:
        artists = len(unsearched)
        minutes = max(1, math.ceil(artists * 0.6 / 60))
        with st.container(border=True):
            text, action = st.columns([3, 1], vertical_alignment="center")
            text.markdown(f"**{plural(len(waiting), 'song')} without genre data.** MusicBrainz may know "
                          f"{'this artist' if artists == 1 else f'these {artists:,} artists'}. "
                          f"Searching takes about {plural(minutes, 'minute')}, or longer when it's busy.")
            if action.button("Find missing genres", width="stretch",
                             help="Clicking anything else on the page stops the search. Genres already found are kept."):
                progress = st.progress(0, text="Searching…")
                resolve(rows, ss.genre_state, [WikidataGenres()] + slow_sources(), lambda f, t: progress.progress(min(f, 1.0), text=t))
                progress.empty()
                ss.assigned = assign(rows, ss.genre_state)
                left = len(pending())
                found = len(waiting) - left
                ss.lookup_summary = ((f"Found a genre for {plural(found, 'song')}. " if found else "No new genres found. ")
                                     + (f"{plural(left, 'song')} still without one. You can set it by hand in the "
                                        "Songs tab." if left else "Every song now has a genre."))
                ss.songs_version += 1  # a new editor, so old edits can't land on other rows
                st.rerun()
    if ss.get("lookup_summary"):
        st.info(ss.lookup_summary)
    for source in all_sources():
        if source.key in ss.genre_state["unavailable"]:
            st.warning(f"The {source.label} search didn't finish: {ss.genre_state['unavailable'][source.key]}. "
                       "Genres already found are kept, and you can search again later.")


def render_playlists_tab(sp, rows, labels):
    ss = st.session_state
    groups = split_by_genre(rows, labels)
    genres = sorted(groups, key=lambda g: (g == UNCLASSIFIED, -len(groups[g])))
    largest = max(len(uris) for uris in groups.values())
    main_name = ss.sources[0]["name"] if len(ss.sources) == 1 else "Genrer"
    minutes = {row["uri"]: row["minutes"] for row in rows}

    listing, column = st.columns([2, 1], gap="large")
    panel = column.container(key="create_panel")
    with panel:
        st.markdown("#### Create")
        mode = st.radio("What to create", [SPLIT, MIX], label_visibility="collapsed")
    with listing:
        st.markdown("#### Genres")
        for genre in genres:
            include, name = f"include_{genre}", f"name_{genre}"
            # Re-assigning keeps the value of a field that is hidden in the other mode.
            ss[include] = ss.get(include, genre != UNCLASSIFIED)
            ss[name] = ss.get(name, f"{main_name} · {genre}"[:100])
            with st.container(border=True):
                left, right = st.columns([1, 1], vertical_alignment="center")
                left.checkbox(f"**{genre}** · {plural(len(groups[genre]), 'song')}", key=include)
                left.progress(len(groups[genre]) / largest)
                if mode == SPLIT:
                    right.text_input(f"Playlist name for {genre}", key=name, max_chars=100,
                                     disabled=not ss[include], label_visibility="collapsed")
    selected = [g for g in genres if ss[f"include_{g}"]]

    with panel:
        if mode == SPLIT:
            specs = [{"name": ss[f"name_{g}"].strip() or f"{main_name} · {g}"[:100], "uris": groups[g]}
                     for g in selected]
        else:
            name = st.text_input("Playlist name", f"{main_name} · Mix"[:100], max_chars=100)
            chosen = {uri for g in selected for uri in groups[g]}
            specs = [{"name": name.strip() or "Genrer mix",
                      "uris": [row["uri"] for row in rows if row["uri"] in chosen]}] if chosen else []
        songs = [uri for spec in specs for uri in spec["uris"]]
        public = st.checkbox("Show on my Spotify profile")
        if specs:
            st.caption(f"{plural(len(specs), 'playlist')}, {plural(len(songs), 'song')}, "
                       f"{sum(minutes[uri] for uri in songs):,.0f} min")
        else:
            st.caption("Select at least one genre.")
        if st.button(f"Create {plural(len(specs), 'playlist')}" if specs else "Create playlists", type="primary",
                     disabled=not specs, width="stretch"):
            ss.created, ss.created_total = [], len(specs)
            progress = st.progress(0, text="Creating playlists…")
            for number, result in enumerate(create_playlists(sp, specs, public, "Created with Genrer"), 1):
                ss.created.append(result)
                progress.progress(number / len(specs), text=f"{number} of {len(specs)}")
            progress.empty()
        render_created()


def render_created():
    results = st.session_state.get("created") or []
    if not results:
        return
    last = results[-1]
    complete = [r for r in results if not r["error"]]
    if last["error"]:
        st.error(f"Created {len(complete)} of {plural(st.session_state.created_total, 'playlist')}. "
                 + ("Spotify refused to create the next one. Disconnect and sign in again to renew access."
                    if getattr(last["error"], "http_status", None) == 403 else spotify_error(last["error"])))
        if last["url"]:
            st.warning(f"“{last['spec']['name']}” is incomplete: it has {last['added']} of "
                       f"{plural(len(last['spec']['uris']), 'song')}. Delete it in Spotify before trying again.")
        if complete:
            st.info("Clear the genres that are already done before trying again, so they aren't duplicated.")
    else:
        st.success(f"{plural(len(complete), 'playlist')} created.")
    links = [f"- [{re.sub(r'([][\\*_`$])', r'\\\1', r['spec']['name'])}]({r['url']})" for r in results if r["url"]]
    if links:
        st.markdown("Open in Spotify:\n" + "\n".join(links))


def render_songs_tab(rows, labels):
    ss = st.session_state
    st.caption("Click a genre twice to change it. Your changes are kept if you search for more genres.")
    search_col, genre_col = st.columns([2, 1])
    search = search_col.text_input("Search", placeholder="Search by song or artist", label_visibility="collapsed",
                                   key="songs_search")
    present = [g for g in GENRES if g in labels.values()]
    genre = genre_col.selectbox("Genre", ["All genres"] + present, label_visibility="collapsed")
    detail = st.toggle("Show where each genre comes from")

    needle = search.casefold()
    frame = pd.DataFrame([{
        "uri": row["uri"], "Song": row["title"], "Artists": row["artists"], "Genre": labels[row["uri"]],
        "Year": row["year"], "Tags": ss.assigned[row["uri"]]["tags"],
        "Reason": "Set by you" if row["uri"] in ss.manual else ss.assigned[row["uri"]]["evidence"],
        "Confidence": 100 if row["uri"] in ss.manual else ss.assigned[row["uri"]]["confidence"],
        "Spotify": row["url"]} for row in rows
        if (genre == "All genres" or labels[row["uri"]] == genre)
        and (needle in row["title"].casefold() or needle in row["artists"].casefold())])
    if frame.empty:
        st.info("No songs match. Try another search or genre.")
        return
    columns = ["Song", "Artists", "Genre"] + (["Confidence", "Reason", "Tags", "Year"] if detail else []) + ["Spotify"]
    # The key covers filters and version: each view gets its own editor, because edits are stored by row position.
    edited = st.data_editor(
        frame, hide_index=True, width="stretch", height=min(560, 38 + 35 * len(frame)), column_order=columns,
        key=f"songs_{ss.songs_version}_{search}_{genre}", disabled=[c for c in frame.columns if c != "Genre"],
        column_config={
            "Genre": st.column_config.SelectboxColumn(options=GENRES, required=True),
            "Confidence": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d",
                                                          help="How sure Genrer is, from 0 to 100."),
            "Reason": st.column_config.TextColumn(help="The source and tag that decided the genre."),
            "Spotify": st.column_config.LinkColumn(display_text="Open"),
        })
    changes = {uri: new for uri, new in zip(edited["uri"], edited["Genre"]) if new != labels[uri]}
    if changes:
        ss.manual.update(changes)
        ss.songs_version += 1
        st.rerun()
    st.caption(f"Showing {len(frame):,} of {plural(len(rows), 'song')}")


def bar_chart(counts, label, order="-x"):
    """Horizontal bars with the song count at the end of each one."""
    data = pd.DataFrame(list(counts.items()), columns=[label, "Songs"])
    base = alt.Chart(data).encode(
        y=alt.Y(f"{label}:N", sort=order, title=None, axis=alt.Axis(labelLimit=180, ticks=False, domain=False)),
        x=alt.X("Songs:Q", title=None, axis=None), tooltip=[label, "Songs"])
    bars = base.mark_bar(color="#1DB954", cornerRadiusEnd=3, size=16)
    values = base.mark_text(align="left", dx=5, color="#FFFFFF").encode(text=alt.Text("Songs:Q", format=","))
    st.altair_chart((bars + values).properties(height=alt.Step(28)), width="stretch")


def length(minutes):
    hours, rest = divmod(round(minutes), 60)
    return f"{hours} h {rest} min" if hours else f"{rest} min"


def render_stats_tab(rows, labels):
    total = sum(row["minutes"] for row in rows)
    classified = sum(label != UNCLASSIFIED for label in labels.values())
    artists = Counter(artist["name"] for row in rows for artist in row_artists(row))
    decades = Counter(f"{row['year'][:3]}0s" for row in rows if row["year"][:4].isdigit())
    columns = st.columns(4)
    columns[0].metric("Songs", f"{len(rows):,}")
    columns[1].metric("Artists", f"{len(artists):,}")
    columns[2].metric("Total length", length(total))
    columns[3].metric("With a genre", f"{classified / len(rows):.0%}")

    st.markdown("#### Songs by genre")
    genres = Counter(labels.values())
    bar_chart(genres, "Genre")
    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("#### Top artists")
        bar_chart(dict(artists.most_common(10)), "Artist")
    with right:
        st.markdown("#### Songs by decade")
        if decades:
            bar_chart(decades, "Decade", order="ascending")
        else:
            st.caption("Spotify has no release dates for these songs.")

    st.markdown("#### Genres in detail")
    minutes, people = Counter(), {}
    for row in rows:
        minutes[labels[row["uri"]]] += row["minutes"]
        people.setdefault(labels[row["uri"]], Counter()).update(a["name"] for a in row_artists(row)[:1])
    st.dataframe(pd.DataFrame([{
        "Genre": genre, "Songs": count, "Share": 100 * count / len(rows), "Total length": length(minutes[genre]),
        "Average song": "{}:{:02d}".format(*divmod(round(60 * minutes[genre] / count), 60)),
        "Top artist": next(iter(people[genre].most_common(1)), ("",))[0],
    } for genre, count in genres.most_common()]), hide_index=True, width="stretch", column_config={
        "Share": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f%%")})


def render_sources(rows):
    """Where the genres come from, and which tags weren't recognized."""
    ss = st.session_state
    state = ss.genre_state
    asked = Counter(source for sources in state["tried"].values() for source in sources)
    provided = Counter(ss.assigned[row["uri"]]["source"] for row in rows)
    with st.expander("Genre sources"):
        st.dataframe(pd.DataFrame([{
            "Source": s.label,
            "Status": "Didn't finish" if s.key in state["unavailable"] else "Searched" if asked[s.key] else "Not searched",
            "Artists searched": asked[s.key], "Songs with a genre": provided[s.label],
        } for s in all_sources()]), hide_index=True, width="stretch")
        unmapped = state["unmapped"].most_common(15)
        if unmapped:
            st.caption("Tags that don't match any Genrer genre. To use one, add it to FAMILIES in genre_service.py.")
            st.dataframe(pd.DataFrame(unmapped, columns=["Tag", "Times seen"]), hide_index=True)


def render_review(sp):
    ss = st.session_state
    rows = ss.tracks
    # Worked out on every run, so an interrupted search still shows what it found.
    ss.assigned = assign(rows, ss.genre_state)
    title, action = st.columns([4, 1], vertical_alignment="center")
    title.markdown("### " + " + ".join(source["name"] for source in ss.sources))
    if action.button("Change playlist", width="stretch"):
        forget_analysis()
        st.rerun()
    labels = current_labels(rows)
    artists = {artist["key"] for row in rows for artist in row_artists(row)}
    found = len(set(labels.values()) - {UNCLASSIFIED})
    st.caption(f"{plural(len(rows), 'song')}, {plural(len(artists), 'artist')}, {plural(found, 'genre')}")
    render_missing(rows)
    playlists, songs, stats = st.tabs(["Playlists", "Songs", "Stats"])
    with playlists:
        render_playlists_tab(sp, rows, labels)
    with songs:
        render_songs_tab(rows, labels)
    with stats:
        render_stats_tab(rows, labels)
    render_sources(rows)


def main():
    st.set_page_config(page_title="Genrer", page_icon="🎧", layout="wide")
    st.html(STYLE)
    sp, user = connect_spotify()
    render_header(user)
    if st.session_state.get("tracks"):
        render_review(sp)
    else:
        render_input(sp)
    render_credits()


if __name__ == "__main__":
    main()
