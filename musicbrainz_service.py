"""MusicBrainz: géneros a nivel de ARTISTA (las grabaciones casi nunca llevan etiquetas).

Permite ~1 petición por segundo, así que se consulta por lotes: una petición traduce los ISRC de
muchos artistas a su identificador (MBID) y otra trae las etiquetas de todos ellos.
"""
import re
import urllib.parse
from pathlib import Path

from genre_service import normalize
from sources_service import Cache, http_json

API = "https://musicbrainz.org/ws/2"
GAP = 1.1
BATCH = 20               # artistas por lote
ISRCS_PER_ARTIST = 2
CACHE_FILE = Path(__file__).with_name(".musicbrainz_cache.json")


def _search(entity, query, limit):
    params = urllib.parse.urlencode({"query": query, "limit": limit, "fmt": "json"})
    return (http_json(f"{API}/{entity}?{params}", GAP) or {}).get(f"{entity}s", [])


def _esc(text):
    return re.sub(r'(["\\])', r"\\\1", text)


def _tags(artist):
    return [[t["name"], float(max(t.get("count") or 0, 1))] for t in artist.get("tags") or [] if t.get("name")]


class MusicBrainzGenres:
    key, label, cap = "musicbrainz", "MusicBrainz", 95

    def __init__(self, cache=None):
        self.cache = cache or Cache(CACHE_FILE)

    def accepts(self, artist):
        return artist["primary"]

    def lookup(self, artists):
        for start in range(0, len(artists), BATCH):
            chunk = artists[start:start + BATCH]
            try:
                ids = self._ids_by_isrc(chunk)
                for artist in chunk:
                    if artist["key"] not in ids:
                        ids[artist["key"]] = self._id_by_name(artist["name"])
                tags = self._tags_by_id({mbid for mbid in ids.values() if mbid})
            finally:
                self.cache.save()
            for artist in chunk:
                yield artist["key"], tags.get(ids[artist["key"]], [])

    def _ids_by_isrc(self, artists):
        """{clave de artista: MBID}. El ISRC identifica la grabación, así que no confunde homónimos."""
        wanted = {}
        for artist in artists:
            isrcs = [(r["ISRC"].upper(), r) for r in artist["tracks"]
                     if re.fullmatch(r"[A-Za-z0-9]{12}", r.get("ISRC") or "")]
            wanted[artist["key"]] = isrcs[:ISRCS_PER_ARTIST]
        credits, missing = {}, []
        for isrc in dict.fromkeys(i for pairs in wanted.values() for i, _ in pairs):
            hit, value = self.cache.get(f"isrc:{isrc}")
            if hit:
                credits[isrc] = value
            else:
                missing.append(isrc)
        if missing:
            for recording in _search("recording", f"isrc:({' OR '.join(missing)})", 100):
                credit = [[c["artist"]["id"], c["artist"].get("name", ""), c.get("name", "")]
                          for c in recording.get("artist-credit", []) if (c.get("artist") or {}).get("id")]
                for isrc in recording.get("isrcs", []):
                    if isrc in missing and credit:
                        credits.setdefault(isrc, credit)
            for isrc in missing:
                if isrc in credits:
                    self.cache.set(f"isrc:{isrc}", credits[isrc])
        ids = {}
        for artist in artists:
            target = normalize(artist["name"])
            for isrc, row in wanted[artist["key"]]:
                credit = credits.get(isrc) or []
                match = next((mbid for mbid, name, credited in credit
                              if target in (normalize(name), normalize(credited))), None)
                # Un solo artista en ambos lados: es el mismo aunque el nombre se escriba distinto.
                if not match and len(credit) == 1 and len(row.get("Artist List") or []) == 1:
                    match = credit[0][0]
                if match:
                    ids[artist["key"]] = match
                    break
        return ids

    def _id_by_name(self, name):
        """Búsqueda por nombre exacto. Si hay homónimos que no se pueden distinguir, no adivina."""
        target = normalize(name)
        hit, value = self.cache.get(f"name:{target}")
        if hit:
            return value
        exact = [a for a in _search("artist", f'artist:"{_esc(name)}"', 25)
                 if normalize(a.get("name", "")) == target]
        candidates = exact if len(exact) == 1 else [a for a in exact if a.get("tags")]
        if len(candidates) != 1:
            return None
        self.cache.set(f"name:{target}", candidates[0]["id"])
        self.cache.set(f"artist:{candidates[0]['id']}", _tags(candidates[0]))
        return candidates[0]["id"]

    def _tags_by_id(self, mbids):
        out, missing = {}, []
        for mbid in sorted(mbids):
            hit, value = self.cache.get(f"artist:{mbid}")
            if hit:
                out[mbid] = value
            else:
                missing.append(mbid)
        if missing:
            found = {a["id"]: _tags(a) for a in _search("artist", f"arid:({' OR '.join(missing)})", 100)}
            for mbid in missing:
                out[mbid] = found.get(mbid, [])
                self.cache.set(f"artist:{mbid}", out[mbid])
        return out
