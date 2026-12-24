"""Wikidata: artist genres found by Spotify artist ID, so namesakes can't be mixed up.

One request covers hundreds of artists, which makes it fast enough to run on every analysis.
Its data is public domain (CC0).
"""
import re
import urllib.parse

from sources_service import http_json

API = "https://query.wikidata.org/sparql"
BATCH = 200
# P1902 is the Spotify artist ID and P136 is the genre.
QUERY = """SELECT DISTINCT ?id ?genre WHERE {
  VALUES ?id { %s }
  ?artist wdt:P1902 ?id ; wdt:P136 ?item .
  ?item rdfs:label ?genre . FILTER(LANG(?genre) = "en")
}"""


class WikidataGenres:
    key, label, cap = "wikidata", "Wikidata", 90

    def accepts(self, artist):
        return bool(re.fullmatch(r"[A-Za-z0-9]{22}", artist["id"] or ""))

    def lookup(self, artists):
        for start in range(0, len(artists), BATCH):
            chunk = artists[start:start + BATCH]
            query = QUERY % " ".join(f'"{artist["id"]}"' for artist in chunk)
            body = urllib.parse.urlencode({"query": query, "format": "json"}).encode()
            data = http_json(API, 1.0, data=body, patience=45) or {}
            genres = {}
            for item in data.get("results", {}).get("bindings", []):
                genres.setdefault(item["id"]["value"], []).append((item["genre"]["value"], 1.0))
            for artist in chunk:
                yield artist["key"], genres.get(artist["id"], [])
