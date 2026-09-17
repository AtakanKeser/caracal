"""Build the recommendation catalog from several public sources.

Inputs (repository-relative, overridable with flags; the last two are optional and come from
`scripts/fetch_sources.py`):
  data/raw/cleaned_tracks.csv         256k tracks with Spotify audio features, release dates,
                                      popularity (the original project's data)
  data/raw/add_genres_state.json      partial artist-genre crawl from the old project. Optional, and on
                                      its way out: it was fetched with Spotify developer credentials
                                      and their terms forbid storing it (scripts/purge_unlicensed.py
                                      deletes it). The build runs without it; do not recreate it.
  data/raw/spotify_2m.parquet         2.36M tracks with audio features (no year / popularity)
  data/raw/spotify_114k_genres.csv    114k tracks with a genre label and popularity

Outputs:
  data/catalog.parquet    one row per track: compact metadata, genres, family bits, region,
                          raw audio features (for filters)
  data/features.npy       float32 matrix, standardized + L2-normalized audio features
  data/search.sqlite      SQLite FTS5 index over name / artist / genres (rowid = catalog index)
  data/catalog_meta.json  feature names, means/stds, family list, build stats

Run:  uv run python scripts/build_catalog.py
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sqlite3
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
OUT_DIR = ROOT / "data"
SEP = "\x1f"  # joins list-valued columns inside the parquet (unit separator, never in names)

# Columns the old cleaning step accidentally divided by 1000. They must live in [0, 1].
SCALE_FIX = ["danceability", "energy", "valence", "acousticness", "speechiness", "liveness"]

# Feature space used for similarity search (order matters, it is saved in meta).
SIMILARITY_FEATURES = [
    "danceability",
    "energy",
    "valence",
    "acousticness",
    "instrumentalness",
    "speechiness",
    "liveness",
    "loudness",
    "tempo",
]

# Coarse genre families shown in onboarding and used by the interpreter.
# Each family matches if any of its patterns matches a genre string.
#
# The Cyrillic, Portuguese and French patterns are the stores' localized names for the same families
# ("Поп", "Хип-хоп/Рэп", "Alternativo", "Banda sonora", "Variété française"), from store-label mapping
# itunes-v2. Genre text is lower-cased but not folded here, so they match with or without accents, and
# "инди" is a whole word so that "Индийская" (Indian) stays out of indie. Measured on the datasets'
# genres, the next rebuild moves: "rock en español" (6,843 occurrences) gains latin; "variété
# française" (3,959) gains pop and world; "dangdut" (208) and "khaleeji" (180) gain world. Chart
# songs' labels such as "Alternativo" gain their families at the same rebuild.
FAMILY_PATTERNS: dict[str, list[str]] = {
    "pop": [
        r"\bpop\b",
        r"synthpop",
        r"britpop",
        r"electropop",
        r"europop",
        r"dance pop",
        r"\bpop-",
        r"k-pop",
        r"j-pop",
        r"поп",
        r"vari[eé]t[eé]",
    ],
    "rock": [
        r"\brock\b",
        r"grunge",
        r"shoegaze",
        r"post-rock",
        r"new wave",
        r"rock-",
        r"alt-rock",
        r"psych-rock",
        r"punk-rock",
        r"\bрок\b",
    ],
    "metal": [r"metal", r"metalcore", r"deathcore", r"thrash", r"doom", r"grindcore"],
    # "rap metal" / "rap rock" belong to metal / rock, not hip hop
    "hip hop": [
        r"hip hop",
        r"hip-hop",
        r"\brap\b(?! metal| rock)",
        r"\btrap\b(?! metal)",
        r"drill",
        r"grime",
        r"boom bap",
        r"хип-хоп",
        r"рэп",
    ],
    "r&b / soul": [r"r&b", r"r-n-b", r"\bsoul\b", r"neo soul", r"quiet storm", r"motown"],
    "electronic": [
        r"\bedm\b",
        r"house",
        r"techno",
        r"trance",
        r"electro",
        r"dubstep",
        r"drum and bass",
        r"drum-and-bass",
        r"\bidm\b",
        r"electronic",
        r"big room",
        r"eurodance",
        r"breakbeat",
        r"garage",
        r"hardstyle",
        r"minimal-techno",
        r"detroit-techno",
        r"chicago-house",
        r"deep-house",
        r"progressive-house",
        r"trip-hop",
        r"\bdance\b",
        r"club",
        r"электрон",
        r"танцевальн",
    ],
    "jazz": [r"jazz", r"bebop", r"swing", r"big band", r"bossa nova", r"bossanova"],
    "blues": [r"blues"],
    "classical": [r"classical", r"baroque", r"orchestra", r"opera", r"romantic era", r"chamber", r"piano"],
    "country": [r"country", r"bluegrass", r"honky tonk", r"honky-tonk"],
    "folk / acoustic": [r"\bfolk\b", r"singer-songwriter", r"americana", r"acoustic", r"songwriter"],
    "indie / alternative": [r"indie", r"alternative", r"lo-fi indie", r"\balt-", r"альтернатив", r"\bинди\b", r"alternativ[oa]"],
    "punk": [r"punk", r"hardcore", r"\bemo\b", r"\bska\b"],
    "latin": [
        r"latin",
        r"reggaeton",
        r"salsa",
        r"bachata",
        r"cumbia",
        r"mariachi",
        r"tango",
        r"flamenco",
        r"samba",
        r"forro",
        r"sertanejo",
        r"pagode",
        r"mpb",
        r"brazil",
        r"spanish",
        r"espa[nñ]ol",
    ],
    "reggae": [r"reggae", r"dancehall", r"\bdub\b"],
    "turkish": [r"turkish", r"arabesk", r"anadolu", r"turkce"],
    "world": [
        r"afrobeat",
        r"afropop",
        r"k-pop",
        r"j-pop",
        r"bollywood",
        r"arab",
        r"fado",
        r"celtic",
        r"desi",
        r"j-idol",
        r"j-dance",
        r"mandopop",
        r"cantopop",
        r"malay",
        r"indian",
        r"iranian",
        r"french",
        r"german",
        r"swedish",
        r"world-music",
        r"khaleeji",
        r"levant",
        r"antilles",
        r"dangdut",
        r"fran[cç]aise",
    ],
    "soundtrack": [
        r"soundtrack",
        r"\bscore\b",
        r"disney",
        r"broadway",
        r"musical",
        r"show-tunes",
        r"anime",
        r"\bost\b",
        r"саундтрек",
        r"banda sonora",
        r"trilha sonora",
    ],
    "funk / disco": [r"funk", r"disco", r"boogie", r"groove"],
    "chill / lo-fi": [
        r"lo-fi",
        r"lofi",
        r"chillhop",
        r"ambient",
        r"chillwave",
        r"downtempo",
        r"\bchill\b",
        r"sleep",
        r"study",
        r"эмбиент",
        r"relaxamento",
        r"natureza",
    ],
}
_COMPILED = {fam: re.compile("|".join(pats)) for fam, pats in FAMILY_PATTERNS.items()}

# Store labels (the iTunes primaryGenreName of track_facts rows and chart songs) are mapped with
# FAMILY_PATTERNS plus the table below, on the folded label. The table is kept apart from the datasets'
# mapping on purpose: measured, adding it to FAMILY_PATTERNS itself would change 53 dataset genre strings
# (106,444 occurrences) such as bolero, c-pop, new age, chanson and adult standards, and that mapping was
# never measured on dataset genres. scripts/build_genre_tiers.py is its only reader.
STORE_MAPPING_VERSION = "itunes-v2"
STORE_FAMILY_PATTERNS: dict[str, list[str]] = {
    "turkish": [r"\bhalk\b", r"\bfantezi\b", r"\bturk\b", r"sanat muzi", r"arabesque", r"\bozgun\b", r"\bturku\b"],
    "latin": [
        r"tropical",
        r"mexican",
        r"urbano",
        r"raices",
        r"bolero",
        r"baladas",
        r"\baxe\b",
        r"south america",
        r"iberia",
        r"\bbanda\b(?! sonora)",  # Mexican banda; the Spanish storefront's "Banda sonora" is a soundtrack
        r"norteno",
        r"corrido",
        r"ranchera",
        r"brasil",
    ],
    "world": [
        r"worldbeat",
        r"\bworld\b",
        r"tamil",
        r"telugu",
        r"malayalam",
        r"kannada",
        r"marathi",
        r"punjabi",
        r"bengali",
        r"bhojpuri",
        r"israeli",
        r"african",
        r"afro-?pop",
        r"afro-?beat",
        r"chanson",
        r"hk-pop",
        r"tai-pop",
        r"\bthai\b",
        r"indo pop",
        r"caribbean",
        r"korean",
        r"japanese",
        r"chinese",
        r"\bc-pop\b",
    ],
    "chill / lo-fi": [r"new age", r"relaxation", r"lounge", r"meditation"],
    "jazz": [r"\bfusion\b", r"standards"],
    "electronic": [r"jungle", r"drum'?n'?bass", r"\bdnb\b"],
    "rock": [r"psychedelic"],
    "pop": [r"adult contemporary"],
}
# Labels that name an audience or an occasion, not a sound, and Apple's catch-all. Checked before any
# pattern, so no pattern added later can give them a family.
STORE_LABELS_UNMAPPED = ("Christian", "Gospel", "Children's Music", "Holiday", "Karaoke", "Worldwide")
_STORE_COMPILED = {fam: re.compile("|".join(pats + STORE_FAMILY_PATTERNS.get(fam, []))) for fam, pats in FAMILY_PATTERNS.items()}

# Language / region of a track from genre strings. Order matters: specific markers before broad
# ones; the first matching region wins. No match = global (mostly anglophone) mainstream.
REGION_PATTERNS: list[tuple[str, str]] = [
    ("turkish", r"turkish|arabesk|anadolu|turkce|türk"),
    ("brazilian", r"brazil|brasil|\bmpb\b|sertanejo|pagode|samba|forr[oó]|bossa nova|\baxe\b|funk carioca|brega|piseiro"),
    ("portuguese", r"portuguese|\bfado\b"),
    (
        "latin",
        r"latin|reggaeton|salsa|bachata|cumbia|mariachi|\btango\b|flamenco|spanish|mexican|argentin|colombian|"
        r"chilean|peruvian|cuban|puerto rican|venezuelan|dominican|\bbanda\b|norte[nñ]|corrido|bolero|ranchera|"
        r"tropical|urbano|latino|merengue|vallenato|dembow|espa[nñ]ol|uruguayan|ecuadorian|guatemalan|boricua",
    ),
    ("french", r"french|chanson|fran[cç]ais|qu[eé]b[eé]c"),
    ("german", r"german|deutsch|schlager|austrian|\bswiss\b|neue deutsche"),
    ("italian", r"italian|\bitalo\b|napoletan"),
    ("japanese", r"japanese|j-pop|j-rock|j-rap|j-idol|j-dance|anime|shibuya|city pop|vocaloid|\benka\b|japan"),
    ("korean", r"korean|k-pop|k-rap|k-indie|k-rock|korea"),
    ("chinese", r"chinese|mandopop|cantopop|c-pop|taiwan|hong kong|mandarin|cantonese|hokkien"),
    (
        "indian",
        r"indian|bollywood|\bdesi\b|hindi|punjabi|tamil|telugu|filmi|bhangra|kannada|malayalam|marathi|bengali|"
        r"sufi|ghazal|carnatic|hindustani",
    ),
    ("filipino", r"filipino|pinoy|\bopm\b|tagalog|philippin"),
    ("indonesian", r"indonesian|malaysian|\bmalay\b|dangdut"),
    ("thai", r"\bthai\b|luk thung"),
    ("vietnamese", r"vietnam|v-pop"),
    (
        "arabic",
        r"\barab|egyptian|lebanese|khaleeji|moroccan|algerian|\brai\b|tunisian|iraqi|syrian|palestinian|jordanian|"
        r"kuwaiti|saudi",
    ),
    ("persian", r"persian|iranian"),
    ("hebrew", r"israeli|hebrew|mizrahi"),
    ("russian", r"russian|ukrainian|belarus|soviet"),
    ("polish", r"polish|polska|disco polo"),
    ("dutch", r"\bdutch\b|nederpop|belgian|flemish|levenslied"),
    ("swedish", r"swedish|svensk"),
    ("norwegian", r"norwegian|norsk"),
    ("danish", r"danish|dansk"),
    ("finnish", r"finnish|suomi|iskelm"),
    ("greek", r"greek|laiko|rebetiko|entehno"),
    ("romanian", r"romanian|manele|moldov"),
    ("hungarian", r"hungarian|magyar"),
    ("czech", r"czech|slovak"),
    ("balkan", r"serbian|croatian|bosnian|bulgarian|balkan|turbo folk|slovenian|macedonian|albanian|yugoslav"),
    (
        "african",
        r"afrobeat|afropop|nigerian|ghanaian|south african|kenyan|amapiano|highlife|\bafro|tanzanian|ugandan|"
        r"congolese|soukous|kwaito|gqom|bongo flava|ethiopian|zambian|zimbabwe|angolan|kizomba|mozambi|senegal|mali",
    ),
    ("caribbean", r"jamaican|dancehall|reggae|soca|calypso|trinidad|haitian|kompa|zouk"),
    ("icelandic", r"icelandic"),
]
_REGION_COMPILED = [(name, re.compile(pat)) for name, pat in REGION_PATTERNS]

# Writing system of the song title (for tracks whose artist has no genre data).
SCRIPT_REGIONS: list[tuple[str, str]] = [
    ("japanese", r"[぀-ヿ]"),
    ("korean", r"[가-힯]"),
    ("chinese", r"[一-鿿]"),
    ("russian", r"[Ѐ-ӿ]"),
    ("greek", r"[Ͱ-Ͽ]"),
    ("arabic", r"[؀-ۿ]"),
    ("hebrew", r"[֐-׿]"),
    ("thai", r"[฀-๿]"),
    ("indian", r"[ऀ-෿]"),
    ("turkish", r"[şğıİ]"),
]
# Vocabulary per language. One STRONG marker is enough on its own; WEAK words need two hits.
STRONG_WORDS: dict[str, list[str]] = {
    "turkish": [r"\başk\b", r"\bsevda\b", r"\bseni\b", r"\bbeni\b", r"\bgibi\b", r"\bdeğil\b", r"\bgönül\b", r"\byüreğ"],
    "brazilian": [r"ão\b", r"\bvoc[eê]\b", r"\bn[aã]o\b", r"cora[cç][aã]o", r"saudade", r"ção\b", r"\bquero\b"],
    "latin": [
        r"ñ",
        r"¿",
        r"¡",
        r"coraz[oó]n",
        r"ción\b",
        r"contigo",
        r"conmigo",
        r"mañana",
        r"canci[oó]n",
        r"\bquiero\b",
        r"\bmujer\b",
    ],
    "italian": [r"perch[eé]", r"\bamore\b", r"\bcuore\b", r"\bnella\b", r"\bdella\b", r"\bragazz"],
    "french": [r"\bje\b", r"\bj'", r"\bc'est\b", r"\bt'aime\b", r"\bqu'", r"l'amour", r"\bavec\b", r"\btoujours\b"],
    "german": [r"ß", r"\bich\b", r"\bnicht\b", r"\bdich\b", r"\bmich\b", r"\bliebe\b", r"\bherz\b"],
}
WEAK_WORDS: dict[str, list[str]] = {
    "turkish": [
        r"\bsen\b",
        r"\bben\b",
        r"\bbir\b",
        r"\bgece\b",
        r"\byok\b",
        r"\bvar\b",
        r"\bkalp\b",
        r"\byar\b",
        r"\bçok\b",
        r"\bolsun\b",
        r"\bbana\b",
        r"\bsana\b",
    ],
    "brazilian": [
        r"\bmeu\b",
        r"\bminha\b",
        r"\btudo\b",
        r"\bmuito\b",
        r"\bcomigo\b",
        r"\bmulher\b",
        r"\bsempre\b",
        r"\bpra\b",
        r"\beu\b",
    ],
    "latin": [
        r"\bsiempre\b",
        r"\bnoche\b",
        r"\best[aá]s?\b",
        r"\beres\b",
        r"\bcuando\b",
        r"\bde la\b",
        r"\bpor qu[eé]\b",
        r"\bamor\b",
        r"\bvida\b",
        r"\bnunca\b",
        r"\btu\b",
        r"\bmi\b",
        r"\bel\b",
        r"\blos\b",
        r"\blas\b",
        r"\bdel\b",
        r"\bcon\b",
        r"\bpara\b",
        r"\bd[ií]as?\b",
        r"\bsol\b",
        r"\bsin\b",
        r"\bcara\b",
        r"\bte\b",
        r"\bque\b",
        r"\bmi[sa]?\b",
    ],
    "italian": [
        r"\bche\b",
        r"\bnon\b",
        r"\bvita\b",
        r"\bnel\b",
        r"\bgli\b",
        r"\bmio\b",
        r"\bmia\b",
        r"\bquesto\b",
        r"\bquesta\b",
        r"\bio\b",
        r"\bsei\b",
        r"\bnotte\b",
        r"\bsempre\b",
        r"\bcon te\b",
        r"\bdi\b",
        r"\bun\b",
        r"\buna\b",
        r"\bil\b",
    ],
    "french": [
        r"\bvie\b",
        r"\bnuit\b",
        r"\bcoeur\b",
        r"\bcœur\b",
        r"\bjamais\b",
        r"\bencore\b",
        r"\bne\b",
        r"\bpas\b",
        r"\bmon\b",
        r"\bma\b",
        r"\bmes\b",
        r"\bles\b",
        r"\bdes\b",
        r"\bpour\b",
        r"\btoi\b",
        r"\bmoi\b",
        r"\bnous\b",
        r"\bvous\b",
        r"\bd'",
        r"\bau\b",
        r"\bdu\b",
        r"\bla\b",
        r"\ble\b",
        r"\bun\b",
        r"\bune\b",
    ],
    "german": [
        r"\bdu\b",
        r"\bund\b",
        r"\bdas\b",
        r"\bder\b",
        r"\bein\b",
        r"\beine\b",
        r"\bmein\b",
        r"\bdein\b",
        r"\bwir\b",
        r"\bist\b",
        r"\bmit\b",
        r"\bauf\b",
        r"\bfür\b",
    ],
}
_STRONG_RX = {reg: re.compile("|".join(pats), re.IGNORECASE) for reg, pats in STRONG_WORDS.items()}
_WEAK_RX = {reg: re.compile("|".join(pats), re.IGNORECASE) for reg, pats in WEAK_WORDS.items()}
_LANGS = list(STRONG_WORDS)
_FOLD_TABLE = str.maketrans({"ı": "i", "ø": "o", "ł": "l", "đ": "d", "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th"})


def fold(text: str) -> str:
    """Search folding (shared with caracal.catalog): lower-case, no diacritics, ı→i etc."""
    t = unicodedata.normalize("NFKD", text).lower()
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return t.translate(_FOLD_TABLE)


# ----------------------------------------------------------------------------- helpers


def parse_list(cell: object) -> list[str]:
    """The sources store lists as Python literals, e.g. "['A', 'B']"; the 114k set uses 'A;B'."""
    if isinstance(cell, (list, tuple, np.ndarray)):
        return [str(x) for x in cell]
    if not isinstance(cell, str) or not cell.strip():
        return []
    s = cell.strip()
    if s.startswith("["):
        try:
            val = ast.literal_eval(s)
            if isinstance(val, (list, tuple)):
                return [str(x) for x in val]
            return [str(val)]
        except (ValueError, SyntaxError):
            return [s.strip("[]'\" ")]
    if ";" in s:
        return [p.strip() for p in s.split(";") if p.strip()]
    return [s]


def families_for(genres: list[str]) -> list[str]:
    joined = " | ".join(g.lower() for g in genres)
    if not joined:
        return []
    return [fam for fam, rx in _COMPILED.items() if rx.search(joined)]


_STORE_UNMAPPED = {fold(label).strip() for label in STORE_LABELS_UNMAPPED}


def store_families_for(label: str) -> list[str]:
    """The families one store label maps to under STORE_MAPPING_VERSION, in family order.

    The label is folded first ("Forró" meets "forro", "Türk Halk Müziği" meets "turk"), and the labels
    that name an audience rather than a sound map to nothing, whatever a pattern would say.
    """
    folded = fold(str(label)).strip()
    if not folded or folded in _STORE_UNMAPPED:
        return []
    return [fam for fam, rx in _STORE_COMPILED.items() if rx.search(folded)]


def _store_labels_in(value: object) -> list[str]:
    if isinstance(value, list | tuple | np.ndarray):
        return [str(x) for x in value if str(x).strip()]
    if isinstance(value, str):
        return [p for p in value.split(SEP) if p.strip()]
    return []


def store_family_bits(labels: pd.Series, families: list[str]) -> tuple[np.ndarray, Counter, Counter]:
    """Family bits against `families` for one entry of store labels per row (a list, or labels joined with SEP).

    Families outside `families` are ignored. Also returns how often each deliberately unmapped label came
    up, and how often each label that maps to no family did, so the build can say what it could not use.
    Each distinct label is mapped once.
    """
    index = {fam: k for k, fam in enumerate(families)}
    cache: dict[str, int | None] = {}
    unmapped: Counter = Counter()
    nothing: Counter = Counter()
    bits = np.zeros(len(labels), dtype="int32")
    for row, value in enumerate(labels.tolist()):
        for label in _store_labels_in(value):
            if label not in cache:
                deliberate = fold(label).strip() in _STORE_UNMAPPED
                cache[label] = None if deliberate else sum(1 << index[f] for f in store_families_for(label) if f in index)
            found = cache[label]
            if found is None:
                unmapped[label] += 1
            elif found == 0:
                nothing[label] += 1
            else:
                bits[row] |= found
    return bits, unmapped, nothing


def region_for(genres: list[str]) -> str:
    joined = " | ".join(g.lower() for g in genres)
    if not joined:
        return ""
    for name, rx in _REGION_COMPILED:
        if rx.search(joined):
            return name
    return ""


def region_from_text(name: str, artist: str = "") -> str:
    """Guess the language of a song from its title's writing system or vocabulary."""
    text = f"{name} {artist}"
    for region, pat in SCRIPT_REGIONS:
        if re.search(pat, text):
            return region
    low = name.lower()
    best, best_key = "", (0, 1)  # (strong hits, total hits); weak-only needs at least two hits
    for region in _LANGS:
        strong = len(_STRONG_RX[region].findall(low))
        weak = len(_WEAK_RX[region].findall(low))
        key = (strong, strong + weak)
        if (strong > 0 or weak >= 2) and key > best_key:
            best, best_key = region, key
    return best


def region_series(genres_text: pd.Series, names: pd.Series, artists: pd.Series) -> pd.Series:
    """Vectorised region tagging for millions of rows: genres first, then title script, then vocabulary."""
    region = pd.Series("", index=names.index, dtype=object)
    gt = genres_text.fillna("")
    for reg, pat in REGION_PATTERNS:
        todo = region == ""
        if not todo.any():
            break
        hit = gt[todo].str.contains(pat, regex=True, na=False)
        region.loc[hit[hit].index] = reg
    text = names.fillna("").astype(str) + " " + artists.fillna("").astype(str)
    for reg, pat in SCRIPT_REGIONS:
        todo = region == ""
        hit = text[todo].str.contains(pat, regex=True, na=False)
        region.loc[hit[hit].index] = reg
    todo = region == ""
    low = names[todo].fillna("").astype(str).str.lower()
    if len(low):
        strong = np.stack([low.str.count(_STRONG_RX[lang].pattern, flags=re.IGNORECASE).to_numpy() for lang in _LANGS], axis=1)
        weak = np.stack([low.str.count(_WEAK_RX[lang].pattern, flags=re.IGNORECASE).to_numpy() for lang in _LANGS], axis=1)
        ok = (strong > 0) | (weak >= 2)
        score = np.where(ok, strong * 1000 + strong + weak, -1)
        best = score.argmax(axis=1)
        chosen = np.where(score.max(axis=1) >= 0, np.asarray(_LANGS, dtype=object)[best], "")
        region.loc[low.index] = chosen
    return region


def family_bits(genres_text: pd.Series) -> np.ndarray:
    """Bit i set = family i (in FAMILY_PATTERNS order) applies. Vectorised."""
    bits = np.zeros(len(genres_text), dtype="int32")
    gt = genres_text.fillna("")
    nonempty = (gt != "").to_numpy()
    sub = gt[nonempty]
    for i, (_fam, rx) in enumerate(_COMPILED.items()):
        hit = np.zeros(len(gt), dtype=bool)
        hit[nonempty] = sub.str.contains(rx.pattern, regex=True, na=False).to_numpy()
        bits |= hit.astype("int32") << i
    return bits


def load_genre_map(path: Path, df: pd.DataFrame) -> tuple[dict[str, list[str]], int]:
    """Map artist id -> genres using the old partial crawl (it looked up each track's first artist)."""
    if not path.exists():
        return {}, 0
    with path.open() as f:
        state = json.load(f)
    crawled: list[list[str]] = state.get("genres", [])
    n = min(len(crawled), len(df))
    artist_to_genres: dict[str, list[str]] = {}
    for ids, genres in zip(df["artist_ids"].iloc[:n], crawled[:n], strict=False):
        if ids and genres:
            artist_to_genres.setdefault(ids[0], list(dict.fromkeys(genres)))
    return artist_to_genres, n


DEDUPE_SUFFIX_RE = re.compile(
    r"\s*[-(\[].*(remaster|version|edit|mix|live|mono|stereo|deluxe|demo|acoustic|instrumental).*$", re.IGNORECASE
)
KEEP_COLUMNS = [
    "id",
    "name",
    "artists",
    "primary_artist",
    "year",
    "popularity",
    "pop_known",
    "known",
    "duration_ms",
    "explicit",
    "explicit_known",
    "language",
    "genres",
    *SIMILARITY_FEATURES,
    "key",
    "mode",
    "has_features",
]


def dedupe_key(name: pd.Series, artist: pd.Series) -> pd.Series:
    return name.str.lower().str.replace(DEDUPE_SUFFIX_RE, "", regex=True).str.strip() + "||" + artist.str.lower()


# ----------------------------------------------------------------------------- sources


def load_base(csv: Path, genres_json: Path, stats: dict) -> pd.DataFrame:
    print(f"reading {csv} …")
    df = pd.read_csv(csv)
    stats["base_rows"] = int(len(df))
    for col in SCALE_FIX:  # fix the /1000 scaling bug of the old pipeline
        if float(df[col].max()) <= 0.0011:
            df[col] = df[col] * 1000.0
    df[SCALE_FIX] = df[SCALE_FIX].clip(0.0, 1.0)
    df["artists"] = df["artists"].map(parse_list)
    df["artist_ids"] = df["id_artists"].map(parse_list)
    df["primary_artist"] = df["artists"].map(lambda a: a[0] if a else "Unknown")
    df["year"] = pd.to_numeric(df["release_date"].astype(str).str[:4], errors="coerce").fillna(0).astype(int)
    df = df[(df["year"] >= 1900) & df["name"].notna() & (df["name"].astype(str).str.strip() != "")].copy()
    df["name"] = df["name"].astype(str).str.strip()
    df["explicit"] = df["explicit"].fillna(0).astype(int).astype(bool)
    df["explicit_known"] = True
    df["language"] = ""  # nobody has said yet; the cards fill this in
    artist_to_genres, crawled = load_genre_map(genres_json, df)
    stats["genre_crawl_rows"] = crawled
    stats["genre_known_artists"] = len(artist_to_genres)

    def row_genres(ids: list[str]) -> list[str]:
        out: list[str] = []
        for aid in ids:
            for g in artist_to_genres.get(aid, ()):
                if g not in out:
                    out.append(g)
        return out

    df["genres"] = df["artist_ids"].map(row_genres)
    df["popularity"] = df["popularity"].fillna(0).astype(int)
    df["pop_known"] = True
    df["known"] = True
    df["has_features"] = True
    return df[KEEP_COLUMNS]


def load_114k(csv: Path) -> pd.DataFrame | None:
    if not csv.exists():
        return None
    g = pd.read_csv(csv)
    g = g.drop_duplicates("track_id")
    return g[["track_id", "artists", "popularity", "track_genre"]]


def load_extra(parquet: Path, genre_rows: pd.DataFrame | None, base: pd.DataFrame, stats: dict) -> pd.DataFrame | None:
    if not parquet.exists():
        return None
    print(f"reading {parquet} …")
    x = pd.read_parquet(parquet)
    stats["extra_rows"] = int(len(x))
    x = x[~x["track_id"].isin(set(base["id"]))]
    x = x.rename(columns={"track_id": "id", "track_name": "name"})
    x = x[x["name"].notna() & (x["name"].astype(str).str.strip() != "")].copy()
    x["name"] = x["name"].astype(str).str.strip()
    x = x[(x["duration_ms"] >= 45_000) & (x["duration_ms"] <= 15 * 60_000) & (x["tempo"] > 0)].copy()
    x["artists"] = x["artists"].map(parse_list)
    x["primary_artist"] = x["artists"].map(lambda a: a[0] if a else "Unknown")
    x["explicit_known"] = x["explicit"].notna()  # 30% of this set never had the flag: unknown, not clean
    x["explicit"] = x["explicit"].fillna(0).astype(int).astype(bool)
    x["language"] = ""
    x["year"] = 0
    x["known"] = False
    x["popularity"] = 0
    x["pop_known"] = False
    x["genres"] = [[] for _ in range(len(x))]

    # genre + popularity by track id from the 114k set
    if genre_rows is not None:
        by_id = genre_rows.set_index("track_id")
        hit = x["id"].isin(by_id.index)
        ids = x.loc[hit, "id"]
        x.loc[hit, "genres"] = pd.Series([[str(g)] for g in by_id.loc[ids, "track_genre"]], index=x.index[hit])
        x.loc[hit, "popularity"] = by_id.loc[ids, "popularity"].fillna(0).astype(int).to_numpy()
        x.loc[hit, "pop_known"] = True
        stats["extra_with_id_genre"] = int(hit.sum())

    # genre by artist name: what we know about an artist from the base catalog and the 114k set
    name_map: dict[str, list[str]] = {}
    for artist, genres in zip(base["primary_artist"], base["genres"], strict=True):
        if genres and artist.lower() not in name_map:
            name_map[artist.lower()] = list(genres)[:6]
    if genre_rows is not None:
        collected: dict[str, list[str]] = {}
        for artists, genre in zip(genre_rows["artists"], genre_rows["track_genre"], strict=True):
            first = parse_list(artists)
            if first:
                lst = collected.setdefault(first[0].lower(), [])
                if str(genre) not in lst and len(lst) < 4:
                    lst.append(str(genre))
        for a, gs in collected.items():
            name_map.setdefault(a, gs)
    empty = x["genres"].map(len) == 0
    lookup = x.loc[empty, "primary_artist"].str.lower().map(name_map)
    found = lookup.notna()
    x.loc[lookup[found].index, "genres"] = lookup[found]
    stats["extra_with_artist_genre"] = int(found.sum())
    x["has_features"] = True
    return x[KEEP_COLUMNS]


def load_new_releases(path: Path, stats: dict) -> pd.DataFrame | None:
    """Current chart songs from scripts/fetch_new_releases.py.

    They arrive with a real release year, a store genre and a preview but no audio features, so they
    are marked has_features=False; the build gives them a zero vector, which scores 0 against every
    taste profile instead of a misleading similarity.
    """
    if not path.exists():
        return None
    rows = json.loads(path.read_text())
    if not rows:
        return None
    df = pd.DataFrame(rows)
    stats["new_release_rows"] = int(len(df))
    df["artists"] = df["artists"].map(list)
    df["genres"] = df["genres"].map(list)
    df["pop_known"] = True
    df["known"] = df["year"].gt(0) & df["genres"].map(len).gt(0)
    df["has_features"] = False
    df["explicit_known"] = True
    df["language"] = ""
    for col in SIMILARITY_FEATURES:
        df[col] = np.nan
    df["key"] = -1
    df["mode"] = -1
    return df[KEEP_COLUMNS]


def apply_card_languages(df: pd.DataFrame, db: Path, stats: dict) -> pd.DataFrame:
    """The language of the lyrics, from the cards a model wrote (enrich_cards.py).

    Nowhere else in the catalog knows it: a region tag is about where music comes from, and plenty
    of Turkish artists sing in English. Only cards the writer stood behind are used, and "Unknown"
    stays unknown rather than becoming a value a filter could match.
    """
    if not db.exists():
        return df
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        try:
            cards = pd.read_sql_query("SELECT track_id, language, confidence FROM track_cards", conn)
        except pd.errors.DatabaseError:
            return df
    cards = cards[(cards["confidence"] != "low") & cards["language"].notna()]
    known = cards[~cards["language"].str.strip().str.lower().isin(["", "unknown"])]
    lookup = known.drop_duplicates("track_id").set_index("track_id")["language"].str.strip().str.title()
    filled = df["id"].map(lookup)
    df.loc[filled.notna(), "language"] = filled[filled.notna()]
    stats["languages_from_cards"] = int(filled.notna().sum())
    stats["language_values"] = int(filled.dropna().nunique())
    return df


def apply_track_facts(df: pd.DataFrame, db: Path, stats: dict) -> pd.DataFrame:
    """Fill blanks from what the stores told us while resolving previews (table `track_facts`)."""
    if not db.exists():
        return df
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        try:
            facts = pd.read_sql_query("SELECT track_id, year, genre, explicit FROM track_facts", conn)
        except pd.errors.DatabaseError:
            return df
    if facts.empty:
        return df
    facts = facts.drop_duplicates("track_id").set_index("track_id")
    idx = df["id"].map(facts["year"])
    fill_year = df["year"].le(0) & idx.notna() & idx.gt(0)
    df.loc[fill_year, "year"] = idx[fill_year].astype(int)
    genre = df["id"].map(facts["genre"])
    fill_genre = (df["genres"].map(len) == 0) & genre.notna() & (genre.astype(str).str.len() > 0)
    df.loc[fill_genre, "genres"] = genre[fill_genre].map(lambda g: [str(g)])
    explicit = df["id"].map(facts["explicit"])
    fill_explicit = (~df["explicit_known"]) & explicit.notna()
    df.loc[fill_explicit, "explicit"] = explicit[fill_explicit].astype(bool)
    df.loc[fill_explicit, "explicit_known"] = True
    stats["facts_explicit_filled"] = int(fill_explicit.sum())
    upgraded = (~df["known"]) & df["year"].gt(0) & (df["genres"].map(len) > 0)
    df.loc[upgraded, "known"] = True  # only ever promotes a row, never demotes one
    stats["facts_year_filled"] = int(fill_year.sum())
    stats["facts_genre_filled"] = int(fill_genre.sum())
    stats["facts_known_upgraded"] = int(upgraded.sum())
    stats["facts_rows"] = int(len(facts))
    return df


# ----------------------------------------------------------------------------- build


def build_fts(path: Path, df: pd.DataFrame, genres_text: pd.Series) -> None:
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute(
        "CREATE VIRTUAL TABLE tracks USING fts5(name, artist, genres, content='', tokenize='unicode61 remove_diacritics 2')"
    )
    names = df["name"].map(fold).tolist()
    artists = df["artists"].map(lambda s: fold(s.replace(SEP, " "))).tolist()
    genres = genres_text.map(fold).tolist()
    rows = ((i, names[i], artists[i], genres[i]) for i in range(len(df)))
    conn.executemany("INSERT INTO tracks(rowid, name, artist, genres) VALUES (?, ?, ?, ?)", rows)
    conn.execute("INSERT INTO tracks(tracks) VALUES ('optimize')")
    conn.commit()
    conn.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", type=Path, default=RAW / "cleaned_tracks.csv")
    ap.add_argument("--genres", type=Path, default=RAW / "add_genres_state.json")
    ap.add_argument("--extra", type=Path, default=RAW / "spotify_2m.parquet")
    ap.add_argument("--extra-genres", type=Path, default=RAW / "spotify_114k_genres.csv")
    ap.add_argument("--new-releases", type=Path, default=RAW / "new_releases.json")
    ap.add_argument("--db", type=Path, default=OUT_DIR / "caracal.sqlite3", help="for the track_facts table")
    ap.add_argument("--no-extra", action="store_true", help="build from the original CSV only")
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    args = ap.parse_args()
    if not args.csv.exists():
        print(f"missing input CSV: {args.csv}", file=sys.stderr)
        return 1

    t0 = time.time()
    stats: dict[str, object] = {}
    base = load_base(args.csv, args.genres, stats)
    frames = [base]
    if not args.no_extra:
        extra = load_extra(args.extra, load_114k(args.extra_genres), base, stats)
        if extra is not None:
            frames.append(extra)
    fresh = load_new_releases(args.new_releases, stats)
    if fresh is not None:
        frames.append(fresh)
        print(f"  {len(fresh)} current chart songs from {args.new_releases.name}")
    df = pd.concat(frames, ignore_index=True)
    df = apply_track_facts(df, args.db, stats)
    df = apply_card_languages(df, args.db, stats)
    print(f"  {len(df)} rows before de-duplication ({time.time() - t0:.0f}s)")

    # de-duplicate remasters / re-releases / the same song from several sources: keep the row with
    # the most metadata, then the most popular
    df["_key"] = dedupe_key(df["name"], df["primary_artist"])
    df = df.sort_values(
        ["has_features", "known", "pop_known", "popularity"], ascending=[False, False, False, False]
    ).drop_duplicates("_key")
    df = df.sort_values(["known", "popularity", "year"], ascending=[False, False, False]).drop(columns="_key")
    df = df.reset_index(drop=True)
    stats["rows_out"] = int(len(df))
    stats["rows_known"] = int(df["known"].sum())

    # genres, families, regions
    genres_text = df["genres"].map(lambda g: " | ".join(x.lower() for x in g))
    stats["rows_with_genres"] = int((genres_text != "").sum())
    bits = family_bits(genres_text)
    stats["rows_with_family"] = int((bits != 0).sum())
    print(f"  families done ({time.time() - t0:.0f}s)")
    region = region_series(genres_text, df["name"], df["primary_artist"])
    stats["rows_with_region"] = int((region != "").sum())
    print(f"  regions done ({time.time() - t0:.0f}s)")

    # similarity feature matrix; the scale comes only from rows that really have features, and rows
    # without any sit at the origin so they score 0 against every taste vector rather than a lie
    has_feats = df["has_features"].to_numpy(dtype=bool)
    feats = df[SIMILARITY_FEATURES].astype("float64").to_numpy()
    means = feats[has_feats].mean(axis=0)
    stds = feats[has_feats].std(axis=0)
    stds[stds == 0] = 1.0
    z = (np.nan_to_num(feats, nan=0.0) - means) / stds
    z[~has_feats] = 0.0
    norms = np.linalg.norm(z, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    z = (z / norms).astype("float32")
    stats["rows_without_features"] = int((~has_feats).sum())

    # write
    args.out.mkdir(parents=True, exist_ok=True)
    out = pd.DataFrame(
        {
            "id": df["id"].astype(str),
            "name": df["name"].astype(str),
            "artists": df["artists"].map(lambda a: SEP.join(a)),
            "primary_artist": df["primary_artist"].astype(str),
            "year": df["year"].astype("int32"),
            "popularity": df["popularity"].astype("int16"),
            "pop_known": df["pop_known"].astype(bool),
            "known": df["known"].astype(bool),
            "duration_ms": df["duration_ms"].astype("int32"),
            "explicit": df["explicit"].astype(bool),
            "explicit_known": df["explicit_known"].astype(bool),
            "language": df["language"].fillna("").astype(str),
            "genres": df["genres"].map(lambda g: SEP.join(g)),
            "family_bits": bits,
            "region": region.astype(str),
            **{f: df[f].astype("float32") for f in SIMILARITY_FEATURES},
            "key": df["key"].fillna(-1).astype("int8"),
            "mode": df["mode"].fillna(-1).astype("int8"),
            "has_features": df["has_features"].astype(bool),
        }
    )
    out.to_parquet(args.out / "catalog.parquet", index=False)
    np.save(args.out / "features.npy", z)
    build_fts(args.out / "search.sqlite", out, genres_text)
    print(f"  search index done ({time.time() - t0:.0f}s)")
    meta = {
        "similarity_features": SIMILARITY_FEATURES,
        "feature_means": means.tolist(),
        "feature_stds": stds.tolist(),
        "families": list(FAMILY_PATTERNS),
        "stats": stats,
    }
    (args.out / "catalog_meta.json").write_text(json.dumps(meta, indent=2))

    print(f"done in {time.time() - t0:.0f}s")
    for k, v in stats.items():
        print(f"  {k:<26} {v}")
    fam_counts = {fam: int(((bits >> i) & 1).sum()) for i, fam in enumerate(FAMILY_PATTERNS)}
    print("  family coverage:", dict(sorted(fam_counts.items(), key=lambda kv: -kv[1])))
    print("  region coverage:", region[region != ""].value_counts().head(12).to_dict())
    print("catalog rebuilt: run scripts/build_genre_tiers.py again; the old genre tiers no longer match")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
