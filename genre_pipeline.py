"""Genre engine: resolves each ARTIST once and applies the result to all of their songs.

It doesn't depend on Spotify or on the interface. It takes songs as dictionaries and a list of
sources (sources_service.py describes what a source is).
"""
from collections import Counter

from genre_service import GENRES, classify_tags, classify_track, match_family, normalize
from sources_service import SourceUnavailable


def new_state():
    return {"results": {}, "tried": {}, "unavailable": {}, "unmapped": Counter()}


def row_artists(row):
    """List of {key, id, name} for a song, in order (the first one is the main artist)."""
    listed = row.get("artist_list") or [{"id": None, "name": n.strip()}
                                        for n in row.get("artists", "").split(",") if n.strip()]
    return [{"id": a.get("id"), "name": a["name"], "key": a.get("id") or "name:" + normalize(a["name"])}
            for a in listed if a.get("name")]


def collect_artists(rows):
    artists = {}
    for row in rows:
        for pos, artist in enumerate(row_artists(row)):
            info = artists.setdefault(artist["key"], {**artist, "primary": False, "tracks": []})
            if pos == 0:
                info["primary"] = True
                info["tracks"].append(row)
    return artists


def resolve(rows, state, sources, progress=None):
    """Query `sources` in order for the artists that have no genre yet. `progress(fraction, text)`."""
    artists = collect_artists(rows)
    for number, source in enumerate(sources):
        state["unavailable"].pop(source.key, None)  # try again: limits are usually temporary
        todo = [a for key, a in artists.items() if key not in state["results"]
                and source.key not in state["tried"].get(key, ()) and source.accepts(a)]
        if not todo:
            continue
        if progress:
            progress(number / len(sources), f"{source.label}: searching {len(todo)} artists…")
        try:
            for done, (key, tags) in enumerate(source.lookup(todo), 1):
                state["tried"].setdefault(key, []).append(source.key)
                hit = classify_tags(tags)
                if hit:
                    hit["confidence"] = min(hit["confidence"], source.cap)
                    state["results"][key] = {**hit, "source": source.label}
                else:
                    state["unmapped"].update(t for t, _ in tags if not match_family(t))
                if progress:
                    progress((number + done / len(todo)) / len(sources),
                             f"{source.label}: {done} of {len(todo)} artists")
        except SourceUnavailable as exc:
            state["unavailable"][source.key] = str(exc)
        except Exception as exc:  # one failing source must not block the others
            state["unavailable"][source.key] = f"unexpected error ({exc})"


def assign(rows, state):
    """Genre, confidence, evidence and source of each song, based on the results per artist."""
    out = {}
    for row in rows:
        chosen = next(((state["results"][a["key"]], pos, a) for pos, a in enumerate(row_artists(row))
                       if a["key"] in state["results"]), None)
        if chosen:
            rec, pos, artist = chosen
            evidence = f"{rec['source']}: {rec['tag']}"
            if pos:
                evidence += f" (featured artist {artist['name']})"
            out[row["uri"]] = {"label": rec["family"], "confidence": rec["confidence"] - (10 if pos else 0),
                               "evidence": evidence, "tags": ", ".join(rec["tags"]),
                               "source": rec["source"], "resolved": True}
        else:
            family, evidence, confidence = classify_track(row["title"], row["artists"], row["source"])
            out[row["uri"]] = {"label": family, "confidence": confidence, "evidence": evidence,
                               "tags": "", "source": "No data", "resolved": False}
    return out


def split_by_genre(rows, labels):
    """{genre: [uri, …]} in the original playlist order, without duplicates or empty genres."""
    groups = {genre: {} for genre in GENRES}
    for row in rows:
        groups[labels[row["uri"]]][row["uri"]] = None
    return {genre: list(uris) for genre, uris in groups.items() if uris}
