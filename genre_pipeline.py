"""Motor de géneros: resuelve cada ARTISTA una vez y propaga su género a todas sus canciones.

No depende de Spotify ni de la interfaz. Recibe canciones como diccionarios y una lista de fuentes
(ver la descripción de una fuente en sources_service.py).
"""
from collections import Counter

from genre_service import GENRES, classify_tags, classify_track, match_family, normalize
from sources_service import SourceUnavailable


def new_state():
    return {"results": {}, "tried": {}, "unavailable": {}, "unmapped": Counter()}


def row_artists(row):
    """Lista de {key, id, name} de una canción, en orden (el primero es el principal)."""
    listed = row.get("Artist List") or [{"id": None, "name": n.strip()}
                                        for n in row.get("Artistas", "").split(",") if n.strip()]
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
    """Consulta `sources` en orden para los artistas aún sin género. `progress(fracción, texto)`."""
    artists = collect_artists(rows)
    for number, source in enumerate(sources):
        state["unavailable"].pop(source.key, None)  # reintentar: los límites suelen ser temporales
        todo = [a for key, a in artists.items() if key not in state["results"]
                and source.key not in state["tried"].get(key, ()) and source.accepts(a)]
        if not todo:
            continue
        if progress:
            progress(number / len(sources), f"{source.label}: consultando {len(todo)} artistas…")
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
                             f"{source.label}: {done}/{len(todo)} artistas")
        except SourceUnavailable as exc:
            state["unavailable"][source.key] = str(exc)
        except Exception as exc:  # un fallo de una fuente no debe impedir usar las demás
            state["unavailable"][source.key] = f"error inesperado ({exc})"


def assign(rows, state):
    """Género, fiabilidad, evidencia y fuente de cada canción a partir de los resultados por artista."""
    out = {}
    for row in rows:
        chosen = next(((state["results"][a["key"]], pos, a) for pos, a in enumerate(row_artists(row))
                       if a["key"] in state["results"]), None)
        if chosen:
            rec, pos, artist = chosen
            evidence = f"{rec['source']}: {rec['tag']}"
            if pos:
                evidence += f" (colaborador {artist['name']})"
            out[row["uri"]] = {"label": rec["family"], "confidence": rec["confidence"] - (10 if pos else 0),
                               "evidence": evidence, "tags": ", ".join(rec["tags"]),
                               "source": rec["source"], "resolved": True}
        else:
            family, evidence, confidence = classify_track(row["Canción"], row["Artistas"], row["Fuente"])
            out[row["uri"]] = {"label": family, "confidence": confidence, "evidence": evidence,
                               "tags": "", "source": "Sin datos", "resolved": False}
    return out


def split_by_genre(rows, labels):
    """{género: [uri, …]} en el orden de la playlist original, sin repetidas ni géneros vacíos."""
    groups = {genre: {} for genre in GENRES}
    for row in rows:
        groups[labels[row["uri"]]][row["uri"]] = None
    return {genre: list(uris) for genre, uris in groups.items() if uris}
