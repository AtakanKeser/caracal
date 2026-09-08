"""Build the recommendation catalog from the legacy Kaggle-derived CSV.

Inputs (relative to the repository root, overridable with flags):
  data/raw/cleaned_tracks.csv       256k tracks with Spotify audio features
  data/raw/add_genres_state.json    partial artist-genre crawl from the old project

Outputs:
  data/catalog.parquet   one row per track: cleaned metadata, genres, families,
                         raw audio features (for filters)
  data/features.npy      float32 matrix, standardized + L2-normalized audio
                         features, row-aligned with the parquet
  data/catalog_meta.json feature names, means/stds, family list, build stats

Run:  uv run python scripts/build_catalog.py
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW_CSV = ROOT / "data" / "raw" / "cleaned_tracks.csv"
RAW_GENRES = ROOT / "data" / "raw" / "add_genres_state.json"
OUT_DIR = ROOT / "data"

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
# Each family matches if any of its patterns matches a Spotify artist genre string.
FAMILY_PATTERNS: dict[str, list[str]] = {
    "pop": [r"\bpop\b", r"synthpop", r"britpop", r"electropop", r"europop", r"dance pop"],
    "rock": [r"\brock\b", r"grunge", r"shoegaze", r"post-rock", r"new wave"],
    "metal": [r"metal", r"metalcore", r"deathcore", r"thrash", r"doom"],
    # "rap metal" / "rap rock" belong to metal / rock, not hip hop
    "hip hop": [r"hip hop", r"\brap\b(?! metal| rock)", r"\btrap\b(?! metal)", r"drill", r"grime", r"boom bap"],
    "r&b / soul": [r"r&b", r"\bsoul\b", r"neo soul", r"quiet storm", r"motown"],
    "electronic": [
        r"\bedm\b",
        r"house",
        r"techno",
        r"trance",
        r"electro",
        r"dubstep",
        r"drum and bass",
        r"\bidm\b",
        r"electronic",
        r"big room",
        r"eurodance",
    ],
    "jazz": [r"jazz", r"bebop", r"swing", r"big band", r"bossa nova"],
    "blues": [r"blues"],
    "classical": [r"classical", r"baroque", r"orchestra", r"opera", r"romantic era", r"chamber"],
    "country": [r"country", r"bluegrass", r"honky tonk"],
    "folk / acoustic": [r"\bfolk\b", r"singer-songwriter", r"americana", r"acoustic"],
    "indie / alternative": [r"indie", r"alternative", r"lo-fi indie"],
    "punk": [r"punk", r"hardcore", r"\bemo\b", r"\bska\b"],
    "latin": [r"latin", r"reggaeton", r"salsa", r"bachata", r"cumbia", r"mariachi", r"tango", r"flamenco"],
    "reggae": [r"reggae", r"dancehall", r"\bdub\b"],
    "turkish": [r"turkish", r"arabesk", r"anadolu", r"turkce"],
    "world": [r"afrobeat", r"afropop", r"k-pop", r"j-pop", r"bollywood", r"arab", r"fado", r"celtic", r"desi"],
    "soundtrack": [r"soundtrack", r"\bscore\b", r"disney", r"broadway", r"musical"],
    "funk / disco": [r"funk", r"disco", r"boogie"],
    "chill / lo-fi": [r"lo-fi", r"lofi", r"chillhop", r"ambient", r"chillwave", r"downtempo"],
}

_COMPILED = {fam: re.compile("|".join(pats)) for fam, pats in FAMILY_PATTERNS.items()}

# Language / region of a track, again from the artist genre strings. Order matters: the first
# matching region wins, so specific markers come before broad ones. Tracks with no match are the
# global (mostly anglophone) mainstream and get an empty tag.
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
    ("japanese", r"japanese|j-pop|j-rock|j-rap|anime|shibuya|city pop|vocaloid|\benka\b|japan"),
    ("korean", r"korean|k-pop|k-rap|k-indie|k-rock|korea"),
    ("chinese", r"chinese|mandopop|cantopop|c-pop|taiwan|hong kong|mandarin|cantonese|hokkien"),
    (
        "indian",
        r"indian|bollywood|\bdesi\b|hindi|punjabi|tamil|telugu|filmi|bhangra|kannada|malayalam|marathi|bengali|sufi|ghazal|carnatic|hindustani",
    ),
    ("filipino", r"filipino|pinoy|\bopm\b|tagalog|philippin"),
    ("indonesian", r"indonesian|malaysian|\bmalay\b|dangdut"),
    ("thai", r"\bthai\b|luk thung"),
    ("vietnamese", r"vietnam|v-pop"),
    (
        "arabic",
        r"\barab|egyptian|lebanese|khaleeji|moroccan|algerian|\brai\b|tunisian|iraqi|syrian|palestinian|jordanian|kuwaiti|saudi",
    ),
    ("persian", r"persian|iranian"),
    ("hebrew", r"israeli|hebrew|mizrahi"),
    ("russian", r"russian|ukrainian|belarus|soviet|russelåter"),
    ("polish", r"polish|polska|disco polo"),
    ("dutch", r"\bdutch\b|nederpop|belgian|flemish|levenslied"),
    ("swedish", r"swedish|swedish|svensk"),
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


def region_for(genres: list[str]) -> str:
    joined = " | ".join(g.lower() for g in genres)
    if not joined:
        return ""
    for name, rx in _REGION_COMPILED:
        if rx.search(joined):
            return name
    return ""


def parse_list(cell: object) -> list[str]:
    """The CSV stores lists as Python literals, e.g. "['A', 'B']"."""
    if isinstance(cell, list):
        return cell
    if not isinstance(cell, str) or not cell.strip():
        return []
    try:
        val = ast.literal_eval(cell)
        if isinstance(val, (list, tuple)):
            return [str(x) for x in val]
        return [str(val)]
    except (ValueError, SyntaxError):
        return [cell.strip("[]'\" ")]


def families_for(genres: list[str]) -> list[str]:
    joined = " | ".join(g.lower() for g in genres)
    if not joined:
        return []
    return [fam for fam, rx in _COMPILED.items() if rx.search(joined)]


def load_genre_map(path: Path, df: pd.DataFrame) -> tuple[dict[str, list[str]], int]:
    """Map artist id -> genres using the partial crawl, then it can be propagated to
    every row that shares an artist. Returns (map, rows covered by the crawl)."""
    if not path.exists():
        return {}, 0
    with path.open() as f:
        state = json.load(f)
    crawled: list[list[str]] = state.get("genres", [])
    n = min(len(crawled), len(df))
    artist_to_genres: dict[str, list[str]] = {}
    first_artist_ids = df["artist_ids"].iloc[:n]
    for ids, genres in zip(first_artist_ids, crawled[:n], strict=False):
        if not ids or not genres:
            continue
        # The crawl looked up the FIRST artist of each track.
        artist_to_genres.setdefault(ids[0], list(dict.fromkeys(genres)))
    return artist_to_genres, n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", type=Path, default=RAW_CSV)
    ap.add_argument("--genres", type=Path, default=RAW_GENRES)
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    args = ap.parse_args()

    if not args.csv.exists():
        print(f"missing input CSV: {args.csv}", file=sys.stderr)
        return 1

    print(f"reading {args.csv} …")
    df = pd.read_csv(args.csv)
    stats: dict[str, object] = {"rows_in": int(len(df))}

    # ---- 1. fix the /1000 scaling bug ----------------------------------------
    for col in SCALE_FIX:
        mx = float(df[col].max())
        if mx <= 0.0011:
            df[col] = df[col] * 1000.0
            print(f"  rescaled {col:<16} max {mx:.6f} -> {df[col].max():.3f}")
        if not (0.0 <= df[col].min() and df[col].max() <= 1.0001):
            print(f"unexpected range for {col}: {df[col].min()}..{df[col].max()}", file=sys.stderr)
            return 1
    df[SCALE_FIX] = df[SCALE_FIX].clip(0.0, 1.0)

    # ---- 2. parse list columns, derive year -----------------------------------
    df["artists"] = df["artists"].map(parse_list)
    df["artist_ids"] = df["id_artists"].map(parse_list)
    df["primary_artist"] = df["artists"].map(lambda a: a[0] if a else "Unknown")
    df["year"] = pd.to_numeric(df["release_date"].astype(str).str[:4], errors="coerce").fillna(0).astype(int)
    df = df[(df["year"] >= 1900) & df["name"].notna() & (df["name"].astype(str).str.strip() != "")]
    df["name"] = df["name"].astype(str).str.strip()
    df["explicit"] = df["explicit"].fillna(0).astype(int).astype(bool)

    # ---- 3. genres (partial crawl + propagation through shared artists) -------
    artist_to_genres, crawled_rows = load_genre_map(args.genres, df)
    stats["genre_crawl_rows"] = crawled_rows
    stats["genre_known_artists"] = len(artist_to_genres)

    def row_genres(ids: list[str]) -> list[str]:
        out: list[str] = []
        for aid in ids:
            for g in artist_to_genres.get(aid, ()):
                if g not in out:
                    out.append(g)
        return out

    df["genres"] = df["artist_ids"].map(row_genres)
    df["families"] = df["genres"].map(families_for)
    df["region"] = df["genres"].map(region_for)
    stats["rows_with_genres"] = int((df["genres"].map(len) > 0).sum())
    stats["rows_with_family"] = int((df["families"].map(len) > 0).sum())
    stats["rows_with_region"] = int((df["region"] != "").sum())

    # ---- 4. de-duplicate remasters / re-releases -------------------------------
    key = df["name"].str.lower().str.replace(r"\s*[-(\[].*(remaster|version|edit|mix|live|mono|stereo).*$", "", regex=True)
    df["_dupkey"] = key + "||" + df["primary_artist"].str.lower()
    df = df.sort_values("popularity", ascending=False).drop_duplicates("_dupkey").drop(columns="_dupkey")
    df = df.sort_values(["year", "popularity"], ascending=[True, False]).reset_index(drop=True)
    stats["rows_out"] = int(len(df))

    # ---- 5. similarity feature matrix ------------------------------------------
    feats = df[SIMILARITY_FEATURES].astype("float64").to_numpy()
    means = feats.mean(axis=0)
    stds = feats.std(axis=0)
    stds[stds == 0] = 1.0
    z = (feats - means) / stds
    norms = np.linalg.norm(z, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    z = (z / norms).astype("float32")

    # ---- 6. write ---------------------------------------------------------------
    args.out.mkdir(parents=True, exist_ok=True)
    keep = [
        "id",
        "name",
        "artists",
        "artist_ids",
        "primary_artist",
        "year",
        "popularity",
        "duration_ms",
        "explicit",
        "genres",
        "families",
        "region",
        *SIMILARITY_FEATURES,
        "key",
        "mode",
    ]
    df[keep].to_parquet(args.out / "catalog.parquet", index=False)
    np.save(args.out / "features.npy", z)
    meta = {
        "similarity_features": SIMILARITY_FEATURES,
        "feature_means": means.tolist(),
        "feature_stds": stds.tolist(),
        "families": list(FAMILY_PATTERNS),
        "stats": stats,
    }
    (args.out / "catalog_meta.json").write_text(json.dumps(meta, indent=2))

    print("done.")
    for k, v in stats.items():
        print(f"  {k:<22} {v}")
    fam_counts = df["families"].explode().value_counts()
    print("  family coverage:")
    for fam, cnt in fam_counts.items():
        print(f"    {fam:<22} {cnt}")
    reg_counts = df.loc[df["region"] != "", "region"].value_counts()
    print("  region coverage:")
    for reg, cnt in reg_counts.head(12).items():
        print(f"    {reg:<22} {cnt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
