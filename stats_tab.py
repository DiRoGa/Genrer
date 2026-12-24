"""Stats tab: interesting facts as text, and charts about the analyzed songs."""
from collections import Counter
from statistics import median

import altair as alt
import pandas as pd
import streamlit as st

from genre_pipeline import row_artists
from genre_service import UNCLASSIFIED

GREEN, INK, MUTED, GRID, SURFACE = "#1DB954", "#FFFFFF", "#9C9C9C", "#303030", "#121212"
# Colorblind-safe order, checked against the app's dark background.
SERIES = ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b")
OTHER, OTHER_COLOR = "Other", "#6b6b6b"
MIN_GROUP = 5  # songs a genre needs before we say anything about what is typical of it


def plural(count, noun):
    return f"{count:,} {noun}" + ("" if count == 1 else "s")


def length(minutes):
    """Long durations, such as 2 days 5 h or 3 h 20 min."""
    hours, rest = divmod(round(minutes), 60)
    if hours >= 24:
        return f"{plural(hours // 24, 'day')} {hours % 24} h"
    return f"{hours} h {rest} min" if hours else f"{rest} min"


def clock(minutes):
    """Length of a song, such as 3:07."""
    return "{}:{:02d}".format(*divmod(round(minutes * 60), 60))


def release_year(row):
    year = row["year"][:4]
    return int(year) if year.isdigit() and int(year) > 1900 else None


def plain(text):
    """Escape Markdown, since song and artist names can contain anything."""
    return "".join("\\" + char if char in "\\`*_[]$~<>#:|" else char for char in text)


def song(row):
    return f"**{plain(row['title'])}** by {plain(row['artists'])}"


def typical(rows, labels, value):
    """{genre: median of value(row)} for the genres with enough songs to talk about."""
    groups = {}
    for row in rows:
        if labels[row["uri"]] != UNCLASSIFIED and value(row):
            groups.setdefault(labels[row["uri"]], []).append(value(row))
    return {genre: median(values) for genre, values in groups.items() if len(values) >= MIN_GROUP}


def facts(rows, labels):
    """Sentences worth telling about these songs, as (heading, Markdown text). Skips what the data can't support."""
    out = []
    genres = Counter(label for label in labels.values() if label != UNCLASSIFIED)
    if genres:
        (top, count), *rest = genres.most_common()
        text = f"**{top}** leads with {plural(count, 'song')}, {count / len(rows):.0%} of the total."
        if rest and rest[0][1] == count:
            text = f"**{top}** and **{rest[0][0]}** are level at the top, with {plural(count, 'song')} each."
        elif rest:
            text += f" **{rest[0][0]}** comes next with {rest[0][1]:,}."
        out.append(("Your sound", text))

    artists = Counter(name for row in rows for name in {a["name"] for a in row_artists(row)})
    if artists:
        most = artists.most_common(1)[0][1]
        leaders = [name for name, count in artists.items() if count == most]
        once = sum(count == 1 for count in artists.values())
        if most == 1:
            text = "Every artist appears just once."
        else:
            text = (f"**{plain(leaders[0])}** appears most, in {plural(most, 'song')}." if len(leaders) == 1 else
                    f"**{plain(leaders[0])}** and **{plain(leaders[1])}** are tied at the top, with "
                    f"{plural(most, 'song')} each." if len(leaders) == 2 else
                    f"{len(leaders)} artists share the top spot, with {plural(most, 'song')} each.")
            if once:
                text += f" {once / len(artists):.0%} of your {len(artists):,} artists appear just once."
        out.append(("Your artists", text))

    dated = [(release_year(row), row) for row in rows if release_year(row)]
    if len(dated) > 1:
        oldest, newest = min(dated, key=lambda x: x[0]), max(dated, key=lambda x: x[0])
        if oldest[0] != newest[0]:
            out.append(("Time travel", f"Your songs span {newest[0] - oldest[0]} years, from {song(oldest[1])} "
                                       f"({oldest[0]}) to {song(newest[1])} ({newest[0]})."))
        eras = typical(rows, labels, release_year)
        if len(eras) > 1:
            old, new = min(eras, key=eras.get), max(eras, key=eras.get)
            if round(eras[old]) != round(eras[new]):
                out.append(("Old and new", f"**{old}** is your most vintage genre, with a typical release year of "
                                           f"{eras[old]:.0f}. **{new}** is the most recent, at {eras[new]:.0f}."))

    timed = [row for row in rows if row["minutes"]]
    if len(timed) > 1:
        short, long = min(timed, key=lambda r: r["minutes"]), max(timed, key=lambda r: r["minutes"])
        if clock(short["minutes"]) != clock(long["minutes"]):
            out.append(("Short and long", f"The shortest song is {song(short)} ({clock(short['minutes'])}). "
                                          f"The longest is {song(long)} ({clock(long['minutes'])})."))
    shared = sum(len(row_artists(row)) > 1 for row in rows)
    if shared:
        out.append(("Better together", f"{plural(shared, 'song')} ({shared / len(rows):.0%}) "
                                       f"{'is a collaboration' if shared == 1 else 'are collaborations'} "
                                       "between two or more artists."))
    return out


# ───────────────────────── Charts ─────────────────────────

def show(chart, height):
    st.altair_chart(chart.properties(height=height).configure(background="transparent").configure_view(strokeWidth=0)
                    .configure_axis(gridColor=GRID, domainColor=GRID, tickColor=GRID, labelColor=MUTED,
                                    titleColor=MUTED, titleFontWeight="normal"), width="stretch")


def names_axis(order):
    return dict(sort=order, title=None, axis=alt.Axis(labelLimit=170, ticks=False, domain=False, labelColor=INK))


def genre_bars(labels):
    counts = sorted(Counter(labels.values()).items(), key=lambda x: (x[0] == UNCLASSIFIED, -x[1]))
    data = pd.DataFrame(counts, columns=["Genre", "Songs"])
    data["Share"] = data["Songs"] / data["Songs"].sum()
    data["Label"] = [f"{songs:,} ({'<1%' if share < 0.005 else f'{share:.0%}'})" for songs, share in zip(data["Songs"], data["Share"])]
    base = alt.Chart(data).encode(
        y=alt.Y("Genre:N", **names_axis(list(data["Genre"]))),
        x=alt.X("Songs:Q", axis=None, scale=alt.Scale(domainMax=data["Songs"].max() * 1.12)),
        tooltip=["Genre", "Songs", alt.Tooltip("Share:Q", format=".1%")])
    bars = base.mark_bar(cornerRadiusEnd=4, size=16).encode(
        color=alt.condition(alt.datum.Genre == UNCLASSIFIED, alt.value(OTHER_COLOR), alt.value(GREEN)))
    show(bars + base.mark_text(align="left", dx=6, color=INK).encode(text="Label"), alt.Step(28))


def series_colors(genres):
    """Color of the biggest genres. A genre keeps its color while it stays among them."""
    previous = st.session_state.get("stats_colors", {})
    top = [genre for genre, _ in genres.most_common(len(SERIES))]
    colors = {genre: previous[genre] for genre in top if genre in previous}
    free = [color for color in SERIES if color not in colors.values()]
    for genre in top:
        if genre not in colors:
            colors[genre] = free.pop(0)
    st.session_state.stats_colors = colors
    return colors


def decade_stack(rows, labels):
    songs = [(release_year(row) // 10 * 10, labels[row["uri"]]) for row in rows
             if release_year(row) and labels[row["uri"]] != UNCLASSIFIED]
    if not songs:
        st.caption("There are no songs with both a genre and a release date.")
        return
    colors = series_colors(Counter(genre for _, genre in songs))
    order = sorted(colors, key=lambda genre: SERIES.index(colors[genre]))
    counts = Counter((decade, genre if genre in colors else OTHER) for decade, genre in songs)
    if any(genre == OTHER for _, genre in counts):
        order.append(OTHER)
    decades = [d for d, _ in songs]
    data = pd.DataFrame([{"Decade": f"{decade}s", "Genre": genre, "Songs": count, "Order": order.index(genre)}
                         for (decade, genre), count in counts.items()])
    show(alt.Chart(data).mark_bar(size=36, stroke=SURFACE, strokeWidth=1).encode(
        x=alt.X("Decade:O", title=None, axis=alt.Axis(labelAngle=0, ticks=False),
                scale=alt.Scale(domain=[f"{d}s" for d in range(min(decades), max(decades) + 1, 10)])),
        y=alt.Y("Songs:Q", title=None, axis=alt.Axis(tickMinStep=1, tickCount=5, domain=False, ticks=False)),
        color=alt.Color("Genre:N", sort=order, scale=alt.Scale(
            domain=order, range=[colors.get(genre, OTHER_COLOR) for genre in order]),
            legend=alt.Legend(title=None, orient="top", columns=3, labelColor=INK, labelLimit=150)),
        order=alt.Order("Order:Q"), tooltip=["Decade", "Genre", "Songs"]), 320)


def year_area(rows):
    years = Counter(year for year in map(release_year, rows) if year)
    if len(years) < 2:
        st.caption("There aren't enough release dates to draw a timeline.")
        return
    data = pd.DataFrame([{"Year": year, "Songs": years[year]} for year in range(min(years), max(years) + 1)])
    base = alt.Chart(data).encode(
        x=alt.X("Year:Q", title=None, scale=alt.Scale(nice=False),
                axis=alt.Axis(format="d", grid=False, tickMinStep=1, tickCount=8)),
        y=alt.Y("Songs:Q", title=None, axis=alt.Axis(tickMinStep=1, tickCount=5, domain=False, ticks=False)),
        tooltip=[alt.Tooltip("Year:Q", format="d"), "Songs"])
    area = base.mark_area(interpolate="monotone", color=GREEN, opacity=0.25,
                          line={"color": GREEN, "strokeWidth": 2})
    # Invisible wide targets, so the tooltip doesn't need a precise pointer.
    nearest = alt.selection_point(nearest=True, on="pointerover", fields=["Year"], empty=False, clear="pointerout")
    targets = base.mark_point(size=200, opacity=0).add_params(nearest)
    dot = base.mark_point(size=70, filled=True, color=GREEN, stroke=SURFACE, strokeWidth=2).transform_filter(nearest)
    show(area + targets + dot, 260)


def artist_dots(rows):
    artists = Counter(name for row in rows for name in {a["name"] for a in row_artists(row)}).most_common(10)
    data = pd.DataFrame(artists, columns=["Artist", "Songs"])
    base = alt.Chart(data).encode(
        y=alt.Y("Artist:N", **names_axis([name for name, _ in artists])),
        x=alt.X("Songs:Q", axis=None, scale=alt.Scale(domainMin=0, domainMax=data["Songs"].max() * 1.1)),
        tooltip=["Artist", "Songs"])
    show(base.mark_rule(color=GREEN, strokeWidth=2, opacity=0.5).encode(x2=alt.datum(0))
         + base.mark_circle(color=GREEN, size=150, opacity=1)
         + base.mark_text(align="left", dx=12, color=INK).encode(text="Songs:Q"), alt.Step(30))


def length_histogram(rows):
    step, last = 0.5, 8  # half-minute bins; everything from 8 minutes up shares the last one
    minutes = [row["minutes"] for row in rows if row["minutes"]]
    if not minutes:
        st.caption("Spotify has no lengths for these songs.")
        return
    bins = Counter(min(int(m / step) * step, last) for m in minutes)
    data = pd.DataFrame([{"Start": n * step, "End": (n + 1) * step, "Songs": bins[n * step],
                          "Length": f"{clock(n * step)} or longer" if n * step == last
                          else f"{clock(n * step)} to {clock((n + 1) * step - 1 / 60)}"}
                         for n in range(int(min(bins) / step), int(max(bins) / step) + 1)])
    show(alt.Chart(data).mark_bar(orient="vertical", color=GREEN, stroke=SURFACE, strokeWidth=2, cornerRadiusEnd=4).encode(
        x=alt.X("Start:Q", title="Minutes", scale=alt.Scale(nice=False, zero=False),
                axis=alt.Axis(grid=False, tickMinStep=1, format="d",
                              labelExpr=f"datum.value == {last} ? '{last}+' : datum.label")),
        x2="End:Q", y2=alt.datum(0),
        y=alt.Y("Songs:Q", title=None, axis=alt.Axis(tickMinStep=1, tickCount=5, domain=False, ticks=False)),
        tooltip=["Length", "Songs"]), 280)


def length_ranges(rows, labels):
    groups = {}
    for row in rows:
        if row["minutes"] and labels[row["uri"]] != UNCLASSIFIED:
            groups.setdefault(labels[row["uri"]], []).append(row["minutes"])
    data = []
    for genre, values in groups.items():
        if len(values) >= MIN_GROUP:
            low, middle, high = pd.Series(values).quantile([0.25, 0.5, 0.75])
            data.append({"Genre": genre, "Low": low, "Middle": middle, "High": high, "Typical song": clock(middle),
                         "Middle half": f"{clock(low)} to {clock(high)}", "Songs": len(values)})
    if not data:
        st.caption(f"This chart needs a genre with at least {MIN_GROUP} songs.")
        return
    data = pd.DataFrame(data).sort_values("Middle", ascending=False)
    base = alt.Chart(data).encode(y=alt.Y("Genre:N", **names_axis(list(data["Genre"]))),
                                  tooltip=["Genre", "Typical song", "Middle half", "Songs"])
    axis = alt.Axis(title="Minutes", tickMinStep=1, format="d", domain=False, ticks=False)
    show(base.mark_bar(color=GREEN, opacity=0.35, size=10, cornerRadius=5).encode(
            x=alt.X("Low:Q", axis=axis, scale=alt.Scale(zero=False, padding=20)), x2="High:Q")
         + base.mark_circle(color=GREEN, size=130, opacity=1).encode(x="Middle:Q")
         + base.mark_text(dy=-13, color=INK).encode(x="Middle:Q", text="Typical song"), alt.Step(40))


def render_stats_tab(rows, labels):
    artists = {artist["key"] for row in rows for artist in row_artists(row)}
    classified = sum(label != UNCLASSIFIED for label in labels.values())
    columns = st.columns(4)
    columns[0].metric("Songs", f"{len(rows):,}")
    columns[1].metric("Artists", f"{len(artists):,}")
    columns[2].metric("Total length", length(sum(row["minutes"] for row in rows)))
    columns[3].metric("With a genre", f"{classified / len(rows):.0%}")

    found = facts(rows, labels)
    if found:
        st.markdown("#### Did you know?")
        for start in range(0, len(found), 2):
            pair = found[start:start + 2]
            for number, (column, (heading, text)) in enumerate(zip(st.columns(len(pair)), pair), start + 1):
                with column.container(border=True, height="stretch", key=f"card_{number}_fact"):
                    st.caption(heading)
                    st.markdown(text)

    st.markdown("#### Songs by genre")
    genre_bars(labels)

    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("#### Genres through the decades")
        decade_stack(rows, labels)
    with right:
        st.markdown("#### Top artists")
        artist_dots(rows)

    st.markdown("#### Songs by release year")
    year_area(rows)

    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("#### How long your songs are")
        length_histogram(rows)
    with right:
        st.markdown("#### Song length by genre")
        length_ranges(rows, labels)
        st.caption("The dot is the typical song. The bar covers the middle half of the genre's songs.")

    with st.expander("See the numbers"):
        minutes = Counter()
        for row in rows:
            minutes[labels[row["uri"]]] += row["minutes"]
        st.dataframe(pd.DataFrame([{
            "Genre": genre, "Songs": count, "Share": f"{count / len(rows):.1%}",
            "Total length": length(minutes[genre]), "Average song": clock(minutes[genre] / count),
        } for genre, count in Counter(labels.values()).most_common()]), hide_index=True, width="stretch")
    st.caption("Release years come from the album on Spotify, so reissues and compilations can look newer than the "
               "original song.")
