"""Genre families and weighted voting over tags."""
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache

UNCLASSIFIED = "Unclassified"

# Each term must appear in only ONE family. When a tag matches several terms, the most
# specific (longest) one wins. The exception is the terms in WEAK, which only count when
# nothing more specific matches. Some terms are in Spanish because the sources' tags are too.
FAMILIES = {
    "Electronic": (
        "electronic", "electronica", "electro", "house", "deep house", "tech house", "techno", "tekno",
        "trance", "psytrance", "goa trance", "drum and bass", "drum & bass", "dnb", "jungle", "dubstep",
        "brostep", "edm", "synthwave", "retrowave", "vaporwave", "ambient", "idm", "rave", "breakbeat",
        "breakcore", "gabber", "happy hardcore", "hardcore techno", "hardstyle", "dance", "electro swing",
        "trip hop", "downtempo", "chillout", "chillwave", "big beat", "uk garage", "future bass", "eurodance",
        "hypertechno", "big room", "speedcore", "frenchcore", "moombahton", "drumstep", "nightcore",
        "melbourne bounce", "electroclash", "hi nrg", "ebm", "bass music", "folktronica"),
    "Hip-Hop & Rap": (
        "hip hop", "hiphop", "rap", "trap", "drill", "grime", "phonk", "boom bap", "gangsta rap",
        "emo rap", "lofi", "lo fi", "rapping", "horrorcore", "crunk", "dirty south", "hyphy", "miami bass"),
    "Rock & Metal": (
        "rock", "rock and roll", "metal", "heavy metal", "nu metal", "metalcore", "thrash", "punk",
        "post punk", "post hardcore", "hardcore punk", "grunge", "emo", "shoegaze", "post rock",
        "hard rock", "indie", "indie rock", "alternative", "alternativo", "britpop", "new wave",
        "psychedelic", "neo psychedelia", "stoner", "screamo", "rockabilly", "darkwave"),
    "Pop": (
        "pop", "hyperpop", "synthpop", "synth pop", "electropop", "k pop", "j pop", "c pop", "dance pop",
        "indie pop", "dream pop", "teen pop", "art pop", "bedroom pop", "power pop", "europop", "disco",
        "city pop", "bubblegum", "shibuya kei", "adult standards", "adult contemporary", "chanson"),
    "R&B, Soul & Funk": (
        "r&b", "rnb", "r and b", "rhythm and blues", "soul", "funk", "motown", "neo soul", "quiet storm",
        "alternative r&b", "contemporary r&b", "urban contemporary", "gospel", "doo wop"),
    "Jazz": ("jazz", "bebop", "swing", "big band", "acid jazz"),
    "Classical": ("classical", "clasica", "baroque", "opera", "orchestral", "symphony", "chamber music",
                  "neoclassical", "contemporary classical"),
    "Latin": (
        "latin", "latino", "latina", "musica latina", "reggaeton", "urbano", "urbano latino", "latin trap",
        "trap latino", "latin pop", "pop latino", "salsa", "bachata", "cumbia", "flamenco", "tango",
        "merengue", "cuarteto", "dembow", "corrido", "corridos tumbados", "regional mexican", "mariachi",
        "norteno", "ranchera", "vallenato", "bolero", "rumba", "rock en espanol",
        "neoperreo", "perreo", "son cubano", "mambo", "guaracha", "rkt", "turreo", "cha cha cha",
        "techengue", "corridos", "sierreno", "musica mexicana", "timba", "trova", "nueva trova", "banda",
        "electrocumbia"),
    "Country & Folk": (
        "country", "folk", "bluegrass", "americana", "celtic", "singer songwriter", "indie folk",
        "alternative country", "honky tonk"),
    "Reggae & Ska": ("reggae", "dancehall", "ska", "ska punk", "dub", "roots reggae", "ragga"),
    "Blues": ("blues",),
    "World": (
        "afrobeat", "afrobeats", "afropop", "amapiano", "world", "world music", "worldbeat", "bhangra",
        "klezmer", "african music", "asian music", "indian music", "brazilian", "mpb", "samba", "bossa nova",
        "forro", "sertanejo", "fado", "bollywood", "zouk", "indian film music"),
    "Soundtracks": (
        "soundtrack", "score", "film score", "original score", "movie soundtrack", "musical", "musicals", "video game music",
        "films games", "ost", "anime"),
}
GENRES = list(FAMILIES) + [UNCLASSIFIED]
WEAK = {"alternative", "alternativo", "indie", "dance", "world", "urbano"}


def normalize(value):
    # Strip accents but keep other alphabets: otherwise all Japanese names would end up equal (empty).
    text = "".join(c for c in unicodedata.normalize("NFKD", str(value)) if not unicodedata.combining(c)).casefold()
    text = re.sub(r"[-_/.]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=1)
def _patterns():
    out = []
    for family, terms in FAMILIES.items():
        for term in terms:
            t = normalize(term)
            out.append((family, t, 1 if t in WEAK else len(t), re.compile(rf"(?<!\w){re.escape(t)}(?!\w)")))
    return tuple(out)


def match_family(label):
    """Return (family, term) for the most specific term found in a label, or None."""
    text = normalize(label)
    best = None
    for family, term, priority, pattern in _patterns():
        if pattern.search(text) and (best is None or priority > best[2]):
            best = (family, term, priority)
    return (best[0], best[1]) if best else None


def classify_tags(tags):
    """Vote families from (tag, weight) pairs; return a result dict or None.

    Tags that do not map to any family (e.g. "seen live", countries) are ignored.
    """
    scores, matched = defaultdict(float), defaultdict(list)
    for name, weight in tags or []:
        hit = match_family(name)
        if not hit:
            continue
        w = max(float(weight or 0), 1.0)
        scores[hit[0]] += w
        matched[hit[0]].append((str(name).strip(), w))
    if not scores:
        return None
    order = list(FAMILIES)
    family = max(scores, key=lambda f: (scores[f], -order.index(f)))
    share = scores[family] / sum(scores.values())
    ranked = [n for n, _ in sorted(matched[family], key=lambda x: -x[1])]
    return {"family": family, "tag": ranked[0], "tags": ranked[:5],
            "confidence": min(95, int(55 + 40 * share))}


def classify_track(title, artists, source=""):
    """Weak last-resort guess from the playlist name only.

    Titles/artist names are deliberately NOT used: "House of the Rising Sun"
    or "Rock the Boat" produced false positives.
    """
    hit = match_family(source) if source else None
    if hit:
        return hit[0], f"Playlist name ({hit[1]})", 20
    return UNCLASSIFIED, "No data found", 0
