"""Cadena de fuentes: se resuelve cada ARTISTA una vez y el género se propaga a todas sus canciones."""
from collections import Counter

from genre_service import classify_tags, classify_track, match_family, normalize
from musicbrainz_service import artist_tags as musicbrainz_artist_tags
from sources_service import Cache, SourceUnavailable, deezer_track_tags, itunes_artist_tags, spotify_artist_tags

QUICK = ("spotify",)                            # rápidas: se ejecutan al analizar
SLOW = ("deezer", "itunes", "musicbrainz")      # lentas: bajo demanda
LABELS = {"spotify": "Spotify", "deezer": "Deezer",
          "itunes": "iTunes", "musicbrainz": "MusicBrainz"}
CAP = {"deezer": 80, "itunes": 70}              # fuentes con géneros muy amplios: menos fiabilidad


def new_state():
    return {"results": {}, "tried": {}, "unavailable": {}, "unmapped": Counter()}


def row_artists(row):
    """Lista de {key, id, name} de una canción, en orden (el primero es el principal)."""
    listed = row.get("Artist List") or [{"id": None, "name": n.strip()}
                                        for n in row.get("Artistas", "").split(",") if n.strip()]
    return [{"id": a.get("id"), "name": a["name"], "key": a.get("id") or "name:" + normalize(a["name"])}
            for a in listed if a.get("name")]


def _fetch(source, info, sp_tags, cache):
    if source == "spotify":
        return sp_tags.get(info["id"], [])
    if source == "deezer":
        merged = []
        for row in [r for r in info["tracks"] if r.get("ISRC")][:3]:
            tags = deezer_track_tags(row["ISRC"], cache)
            merged += tags
            if classify_tags(tags):
                return tags
        return merged
    if source == "itunes":
        return itunes_artist_tags(info["name"], cache)
    isrc = next((r["ISRC"] for r in info["tracks"] if r.get("ISRC")), "")
    return musicbrainz_artist_tags(info["name"], isrc, cache)


def resolve(sp, rows, state, sources, progress=None):
    """Consulta `sources` para los artistas aún sin género. `progress(fracción, texto)`."""
    cache = Cache()
    artists = {}
    for row in rows:
        for pos, artist in enumerate(row_artists(row)):
            info = artists.setdefault(artist["key"], {**artist, "primary": False, "tracks": []})
            if pos == 0:
                info["primary"] = True
                info["tracks"].append(row)
    for number, source in enumerate(sources):
        state["unavailable"].pop(source, None)  # reintentar: el límite de ritmo suele ser temporal
        todo = [k for k, a in artists.items() if k not in state["results"]
                and source not in state["tried"].get(k, ())
                and (a["id"] if source == "spotify" else a["primary"])]
        sp_tags = {}
        if source == "spotify" and todo:
            try:
                sp_tags = spotify_artist_tags(sp, [artists[k]["id"] for k in todo], cache)
            except Exception as exc:
                state["unavailable"][source] = f"la API no devolvió datos ({exc})"
                continue
        errors = 0
        for index, key in enumerate(todo):
            info = artists[key]
            try:
                tags = _fetch(source, info, sp_tags, cache)
            except SourceUnavailable as exc:
                state["unavailable"][source] = str(exc)
                break
            except Exception:
                errors += 1
                if errors >= 5:
                    state["unavailable"][source] = "demasiados errores de red"
                    break
                continue
            state["tried"].setdefault(key, []).append(source)
            hit = classify_tags(tags)
            if hit:
                hit["confidence"] = min(hit["confidence"], CAP.get(source, 95))
                state["results"][key] = {**hit, "source": source}
            else:
                state["unmapped"].update(t for t, _ in tags if not match_family(t))
            if progress:
                progress((number + (index + 1) / len(todo)) / len(sources),
                         f"{LABELS[source]}: {index + 1}/{len(todo)} artistas")
            if index % 25 == 24:
                cache.save()
        cache.save()


def assign(rows, state):
    """Género, fiabilidad, evidencia y fuente de cada canción a partir de los resultados por artista."""
    out = {}
    for row in rows:
        chosen = next(((state["results"][a["key"]], pos, a) for pos, a in enumerate(row_artists(row))
                       if a["key"] in state["results"]), None)
        if chosen:
            rec, pos, artist = chosen
            evidence = f"{LABELS[rec['source']]}: {rec['tag']}"
            if pos:
                evidence += f" (colaborador {artist['name']})"
            out[row["uri"]] = {"label": rec["family"], "confidence": rec["confidence"] - (10 if pos else 0),
                               "evidence": evidence, "tags": ", ".join(rec["tags"]),
                               "source": LABELS[rec["source"]], "resolved": True}
        else:
            family, evidence, confidence = classify_track(row["Canción"], row["Artistas"], row["Fuente"])
            out[row["uri"]] = {"label": family, "confidence": confidence, "evidence": evidence,
                               "tags": "", "source": "Sin datos", "resolved": False}
    return out
