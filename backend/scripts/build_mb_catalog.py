"""Build the catalog from MusicBrainz: one record per song version, every field from a CC0 source.

The catalog in use comes from Spotify-derived datasets and leaves with the rebuild (docs/roadmap.md;
the discovery architecture note of 2026-09-12). This builds its successor beside it, in data/mb/,
from what scripts/extract_mb_recordings.py, fetch_listens.py and fetch_wikidata.py gathered:

  scope     the canonical recordings ListenBrainz knows at least MIN_LISTENERS listeners for in
            English and OTHER_MIN_LISTENERS in any other language or none, each language's
            LANGUAGE_FLOOR most listened whatever their count, and every song a listener of ours has
            been shown, played or judged
  records   each canonical group split by version (caracal.versions); a group's record is its
            original version where it has one, else the canonical recording's own. A song from the
            history adds the version it maps to (a "- Live" title, the group's live version)
  fields    title and credit from the canonical dump; year and its precision, length, version and
            language from the full export, the year from an earlier namesake where one is the same
            song (namesake_years); families from Wikidata's genres and scenes
            (scripts/wikidata_genres.py); the region tag from the language, or where it names none
            from the artist's country (K-pop's tracklists are in English); listens and listeners
            from ListenBrainz, and popularity as their percentile within the record's language

A record's id is "mb-" and sixteen hex digits of the SHA-1 of its canonical recording and version,
so the same song keeps its id from one build to the next while the canonical choice holds. The
columns the app reads keep their names (id, name, artists, primary_artist, year, popularity,
pop_known, duration_ms, explicit, language, genres, family_bits, region...), with what the new
sources cannot say marked unknown: no explicit flag (explicit_known false) and no Spotify audio
features (has_features false).

Also written: data/mb/id_remap.parquet, every matched song's old id beside its record, for the
history migration (scripts/migrate_history.py), and search.sqlite, the FTS index the app's search
reads. Nothing here is committed; data/ is gitignored.

Usage: uv run python scripts/build_mb_catalog.py [--min-listeners N]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from build_catalog import SEP, build_fts
from wikidata_genres import KEEP, LATIN, SCENE_LANGUAGES, Artist, Graph, scene

from caracal.matching import _JOIN, LENGTH_TOLERANCE_MS, TAKES, fold, fold_name
from caracal.mbdata import ARCHIVE, DUMP, FACTS, REDIRECT, redirect_frame
from caracal.versions import VERSIONS, title_version, version_of

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = DATA / "mb"
# The defaults keep the catalog near the old one's size: on half of the canonical recordings asked,
# 100 listeners kept 2.26 million and a floor of 20,000 per language added about 320,000, most of
# them Turkish, Korean, Chinese and Hindi songs the threshold had left out (measure_scope.py)
MIN_LISTENERS = 100
# Every other language, and none, at a quarter of it (chosen 2026-10-15): ListenBrainz's listeners
# under-hear them, and 25 kept 70.9 % of the open-sources sample against 63.3 %, the Latin region's
# 50.9 % against 22.6 %, for 3.56 million records against 2.99 (docs/evals.md)
OTHER_MIN_LISTENERS = 25
ENGLISH = "eng"
LANGUAGE_FLOOR = 20_000  # each language's most listened recordings kept whatever the threshold
FLOOR_MIN_LISTENERS = 2  # ...among those with at least this many listeners
# a record of the same artist, title and version, as long to within the matcher's tolerance, is the
# same song: remasters differ by a few seconds of fade or silence ("Breathe" 2:48.7 and 2:45.0)
NAMESAKE_TOLERANCE_MS = LENGTH_TOLERANCE_MS
_BRACKETS = re.compile(r"\s*[(\[][^)\]]*[)\]]")
_DASH_SUFFIX = re.compile(r"\s+[-–]\s+.*$")
# titles too common to say two records are one song
GENERIC_TITLES = {"intro", "outro", "interlude", "untitled", "skit", "prelude", "reprise", "hiddentrack", "bonustrack"}
# a release language as the region tag the recommender's quotas read (the old catalog's own names)
REGIONS = {
    "tur": "turkish", "ota": "turkish", "spa": "latin", "por": "brazilian", "fra": "french", "deu": "german",
    "zho": "chinese", "cmn": "chinese", "yue": "chinese", "jpn": "japanese", "hin": "indian", "pan": "indian",
    "tam": "indian", "tel": "indian", "rus": "russian", "kor": "korean", "ita": "italian", "swe": "swedish",
    "fin": "finnish", "ind": "indonesian", "fil": "filipino", "tgl": "filipino", "heb": "hebrew", "tha": "thai",
}  # fmt: skip
# where the language names none (K-pop's tracklists are written in English), the artist's country
# gives the region, as Spotify's "k-pop" and "swedish pop" did for the old catalog (Wikidata QIDs)
COUNTRY_REGIONS = {
    "Q884": "korean", "Q17": "japanese", "Q148": "chinese", "Q865": "chinese", "Q8646": "chinese",
    "Q668": "indian", "Q155": "brazilian", "Q142": "french", "Q183": "german", "Q40": "german",
    "Q38": "italian", "Q159": "russian", "Q43": "turkish", "Q34": "swedish", "Q33": "finnish",
    "Q252": "indonesian", "Q928": "filipino", "Q801": "hebrew", "Q869": "thai",
    "Q766": "caribbean", "Q754": "caribbean", "Q244": "caribbean",
    "Q1033": "african", "Q117": "african", "Q258": "african", "Q1041": "african", "Q912": "african",
    "Q114": "african", "Q974": "african", "Q1008": "african", "Q1009": "african",
    **{q: "latin" for q in LATIN if q != "Q155"},
}  # fmt: skip


@dataclass
class Sources:
    dump: Path = DUMP
    archive: Path = ARCHIVE
    redirect: str = REDIRECT
    facts: Path = FACTS
    popularity: Path = DATA / "raw" / "listenbrainz" / "popularity.parquet"
    artists: Path = DATA / "raw" / "wikidata" / "artists.parquet"
    genres: Path = DATA / "raw" / "wikidata" / "genres.parquet"
    matches: Path = DATA / "probe" / "matching" / "matches.csv"
    neighbours: Path = DATA / "raw" / "listenbrainz" / "artist_neighbours.parquet"
    families: list[str] = field(default_factory=lambda: json.loads((DATA / "catalog_meta.json").read_text())["families"])


def record_id(canonical: str, version: str) -> str:
    return "mb-" + hashlib.sha1(f"{canonical}/{version}".encode()).hexdigest()[:16]


def read_popularity(path: Path) -> pd.DataFrame:
    """recording_mbid, listens, listeners; a fetch still running is read from its CSV."""
    if path.suffix == ".parquet" and path.exists():
        return pd.read_parquet(path)
    csv_path = path.with_suffix(".csv")
    df = pd.read_csv(  # a fetch still running may have half a line at the end
        csv_path, usecols=["recording_mbid", "listens", "listeners"], dtype={"recording_mbid": str}, on_bad_lines="skip"
    ).dropna()
    return df.drop_duplicates("recording_mbid", keep="last")


def history_records(matches: Path) -> pd.DataFrame:
    """The certain matches: old track id, canonical recording, the version the song maps to."""
    m = pd.read_csv(matches, dtype=str).fillna("")
    m = m[m["certain"] == "True"]
    wanted = m["version"].map(lambda v: TAKES.get(v, "original"))
    version = m["record_version"].where(m["record_version"] != "", wanted)
    return pd.DataFrame({"track_id": m["track_id"], "canonical": m["recording_mbid"], "version": version})


def canonical_rows(dump: Path, scope: set[str]) -> pd.DataFrame:
    """The canonical dump's rows for these recordings."""
    cols = ["artist_mbids", "artist_credit_name", "release_mbid", "release_name", "recording_mbid", "recording_name", "score"]
    parts = []
    for chunk in pd.read_csv(dump, usecols=cols, dtype=str, chunksize=1_000_000, keep_default_na=False):
        parts.append(chunk[chunk["recording_mbid"].isin(scope)])
    return pd.concat(parts, ignore_index=True).drop_duplicates("recording_mbid")


def classify(facts: pd.DataFrame) -> list[str]:
    """caracal.versions.version_of for every recording."""
    return [
        version_of(c, int(w), int(r)) for c, w, r in zip(facts["comment"], facts["work_flags"], facts["rg_flags"], strict=True)
    ]


def versions_table(groups: pd.DataFrame, facts: pd.DataFrame, titles: pd.Series | None = None) -> pd.DataFrame:
    """One row per (canonical, version): the representative recording, its length and language, the
    version's earliest release (bootlegs only where nothing else is dated) and its release count.
    A group's title (canonical MBID -> title) that names a version gives it to every recording of
    the group nothing else gave one (caracal.versions.split_group)."""
    f = groups.merge(facts, on="recording_mbid", how="inner")
    f["version"] = classify(f)
    if titles is not None:
        named = f["canonical"].map(titles.map(title_version)).fillna("original")
        f["version"] = f["version"].where((f["version"] != "original") | (named == "original"), named)
    f["is_canonical"] = f["recording_mbid"] == f["canonical"]
    f["released_on"] = f["first_release"].where(f["first_release"] > 0, np.nan)
    f["any_date"] = f["first_date"].where(f["first_date"] > 0, np.nan)
    # the canonical recording stands for its version; otherwise the one on most official releases, then the earliest
    f = f.sort_values(
        ["canonical", "version", "is_canonical", "official", "first_date"], ascending=[True, True, False, False, True]
    )
    g = f.groupby(["canonical", "version"], sort=False)
    v = g.agg(
        representative=("recording_mbid", "first"),
        length_ms=("length_ms", "first"),
        language=("language", "first"),
        language_share=("language_share", "first"),
        recordings=("recording_mbid", "size"),
        releases=("releases", "sum"),
        first_release=("released_on", "min"),
        first_any=("any_date", "min"),
    ).reset_index()
    v["first_date"] = v["first_release"].fillna(v["first_any"]).fillna(0).astype(np.int64)
    own = f[f["is_canonical"]].set_index("canonical")["version"]
    v["own"] = v["canonical"].map(own).fillna("")
    return v.drop(columns=["first_release", "first_any"])


def primary_versions(v: pd.DataFrame) -> pd.DataFrame:
    """Each group's record: its original version where it holds one, else the canonical recording's own."""
    rank = np.where(v["version"] == "original", 0, np.where(v["version"] == v["own"], 1, 2))
    best = v.assign(rank=rank).sort_values(["canonical", "rank"]).drop_duplicates("canonical")
    return best[best["rank"] < 2].drop(columns="rank")


def precision(date: int) -> str:
    if not date:
        return ""
    return "day" if date % 100 else "month" if date % 10000 else "year"


def split_credit(credit: str, n: int) -> list[str]:
    """A credit as its artists' names: whole when it credits one artist ("Simon & Garfunkel"), split on
    its joining words when that gives as many names as it credits artists, else whole."""
    if n <= 1:
        return [credit]
    parts = [p.strip() for p in _JOIN.split(credit) if p and p.strip()]
    return parts if len(parts) == n else [credit]


def families_of_artists(artists_path: Path, genres_path: Path, keep: str = "half") -> tuple[dict, dict, dict]:
    """(per artist MBID its families, its genre labels, its region by country), from fetch_wikidata.py's files."""
    g = pq.read_table(genres_path).to_pandas()
    graph = Graph(
        labels=dict(zip(g["qid"], g["label"], strict=True)),
        parents={q: list(p) for q, p in zip(g["qid"], g["parents"], strict=True)},
    )
    a = pq.read_table(artists_path).to_pandas()
    of_genre = {q: graph.families(q)[0] for q in {q for gs in a["genres"] for q in gs}}  # each genre walked once
    fams, labels, regions = {}, {}, {}
    for mbid, genres, countries in zip(a["artist_mbid"], a["genres"], a["countries"], strict=True):
        found = sorted({COUNTRY_REGIONS[c] for c in countries if c in COUNTRY_REGIONS})
        if len(found) == 1:  # two countries that disagree say nothing
            regions[mbid] = found[0]
        artist = Artist(set(genres), set(countries))
        named = Counter(f for q in artist.genres for f in of_genre[q])
        top = max(named.values(), default=0)
        fams[mbid] = frozenset(f for f, n in named.items() if KEEP[keep](n, top)) | scene(artist.countries)
        labels[mbid] = [graph.labels.get(q, "") for q in sorted(artist.genres) if graph.labels.get(q)]
    return fams, labels, regions


FACT_COLUMNS = [
    "recording_mbid",
    "first_date",
    "first_release",
    "official",
    "releases",
    "rg_flags",
    "work_flags",
    "length_ms",
    "comment",
    "language",
    "language_share",
]


def assemble(
    records: pd.DataFrame,
    fams_of: dict,
    labels_of: dict,
    region_of: dict,
    families: list[str],
    pop: pd.DataFrame,
    language_names: dict[str, str] | None = None,
) -> pd.DataFrame:
    """The catalog's columns for these records (popularity is set over the whole catalog afterwards)."""
    language_names = language_names or {}
    records = records.copy()
    records["artist_list"] = records["artist_mbids"].str.split(",").map(lambda xs: [x.strip() for x in xs if x.strip()])
    names = [split_credit(c, len(a)) for c, a in zip(records["artist_credit_name"], records["artist_list"], strict=True)]
    fam_index = {f: i for i, f in enumerate(families)}
    bits, genres_text = [], []
    for artists, language in zip(records["artist_list"], records["language"], strict=True):
        fams = set().union(*(fams_of.get(a, frozenset()) for a in artists))
        if language in SCENE_LANGUAGES:
            fams.add(SCENE_LANGUAGES[language])
        bits.append(sum(1 << fam_index[f] for f in fams if f in fam_index))
        genres_text.append(SEP.join(list(dict.fromkeys(label for a in artists for label in labels_of.get(a, [])))[:6]))
    bits = np.array(bits, dtype=np.int32)
    # ListenBrainz counts a group's listens on its canonical recording, the song as it is mostly
    # heard: a second version a history song added does not inherit them
    primary = records["primary"].to_numpy(dtype=bool) if "primary" in records else np.ones(len(records), dtype=bool)
    listeners = np.where(primary, records["canonical"].map(pop["listeners"]).fillna(0).astype(np.int64).to_numpy(), 0)
    listens = np.where(primary, records["canonical"].map(pop["listens"]).fillna(0).astype(np.int64).to_numpy(), 0)
    return pd.DataFrame(
        {
            "id": [record_id(c, ver) for c, ver in zip(records["canonical"], records["version"], strict=True)],
            "name": records["recording_name"].to_numpy(),
            "artists": [SEP.join(xs) for xs in names],
            "primary_artist": [xs[0] if xs else "" for xs in names],
            "artist_mbids": records["artist_list"].map(SEP.join).to_numpy(),
            "year": (records["first_date"] // 10000).astype(np.int32).to_numpy(),
            "date": records["first_date"].astype(np.int64).to_numpy(),
            "date_precision": records["first_date"].map(precision).to_numpy(),
            "duration_ms": records["length_ms"].fillna(0).astype(np.int64).to_numpy(),
            "version": records["version"].to_numpy(),
            # the language's name, as the app's language filter and the old catalog's cards have it;
            # the ISO 639-3 code beside it
            "language": records["language"].fillna("").map(lambda c: language_names.get(c, c)).to_numpy(),
            "language_code": records["language"].fillna("").to_numpy(),
            "language_share": records["language_share"].fillna(0).astype(np.int16).to_numpy(),
            "genres": genres_text,
            "family_bits": bits,
            "region": [
                REGIONS.get(language) or next((region_of[a] for a in artists if a in region_of), "")
                for language, artists in zip(records["language"].fillna(""), records["artist_list"], strict=True)
            ],
            "pop_known": listeners > 0,
            "listens": listens,
            "listeners": listeners,
            "known": (records["first_date"].to_numpy() > 0) & (bits > 0),  # a year and a family, as before
            "explicit": False,
            "explicit_known": False,
            "has_features": False,
            "canonical_mbid": records["canonical"].to_numpy(),
            "recording_mbid": records["representative"].to_numpy(),
            "release_mbid": records["release_mbid"].to_numpy(),
            "release_name": records["release_name"].to_numpy(),
            "recordings": records["recordings"].astype(np.int32).to_numpy(),
            "releases": records["releases"].astype(np.int32).to_numpy(),
        }
    )


def song_parts(catalog: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series]:
    """A record's first artist folded with a leading "the" aside, its title without brackets or a
    dash suffix, and its whole title, folded: the parts that say two records are one song."""
    artist = catalog["primary_artist"].map(fold_name).str.replace(r"^the", "", regex=True)
    title = catalog["name"].map(fold)
    stem = catalog["name"].map(lambda t: fold(_DASH_SUFFIX.sub("", _BRACKETS.sub("", t))))
    return artist, stem.where(stem != "", title), title


def song_keys(parts: tuple[pd.Series, pd.Series, pd.Series]) -> pd.Series:
    """One key for every version and namesake of a song ("Breathe" and "Breathe (in the Air)", a
    take and its live version), for the queue's rule against playing a song twice in one queue."""
    artist, stem, _ = parts
    return artist + "|" + stem


def namesake_years(
    catalog: pd.DataFrame, tolerance_ms: int = NAMESAKE_TOLERANCE_MS, parts: tuple[pd.Series, pd.Series, pd.Series] | None = None
) -> np.ndarray:
    """Each record's year, or the earliest year of a namesake that is the same song.

    MusicBrainz groups recordings by credit and title, so a reissue can stand apart from the song it
    reissues, and ListenBrainz may count the song's listeners on it: "Breathe (in the Air)" from the
    2023 Dark Side of the Moon, "Smashing Pumpkins" on a 2023 Siamese Dream where the 1993 one says
    "The Smashing Pumpkins". A namesake is a record of the same first artist (a leading "the"
    aside), the same title without its brackets or dash suffix, and the same version; it is the same
    song when the two lengths are within `tolerance_ms`, or when one is unknown and the whole titles
    agree. A record takes the earliest such year, or its first where it had none."""
    artist, stem, title = parts if parts is not None else song_parts(catalog)
    df = pd.DataFrame(
        {
            "row": np.arange(len(catalog)),
            "key": artist + "|" + stem + "|" + catalog["version"],
            "title": title,
            "year": catalog["year"].to_numpy(),
            "length": catalog["duration_ms"].to_numpy(),
        }
    )
    df = df[df["key"].duplicated(keep=False) & ~stem.isin(GENERIC_TITLES).to_numpy() & (artist != "").to_numpy()]
    pairs = df.merge(df[df["year"] > 0], on="key", suffixes=("", "_n"))
    pairs = pairs[(pairs["row"] != pairs["row_n"]) & ((pairs["year"] == 0) | (pairs["year_n"] < pairs["year"]))]
    measured = (pairs["length"] > 0) & (pairs["length_n"] > 0)
    same = np.where(measured, (pairs["length"] - pairs["length_n"]).abs() <= tolerance_ms, pairs["title"] == pairs["title_n"])
    earliest = pairs[same].groupby("row")["year_n"].min()
    years = catalog["year"].to_numpy().copy()
    years[earliest.index.to_numpy()] = earliest.to_numpy()
    return years


def write_neighbours(catalog: pd.DataFrame, neighbours: Path, out: Path) -> int:
    """ListenBrainz's co-listening edges between the catalog's own artists, beside the catalog
    (fetch_neighbours.py gathers them for every artist it credits), for the scorer's co-listening
    term. Returns the edges written."""
    artists = {a for joined in catalog["artist_mbids"] for a in joined.split(SEP) if a}
    edges = pd.read_parquet(neighbours)
    edges = edges[edges["artist_mbid"].isin(artists) & edges["neighbour_mbid"].isin(artists)]
    edges.to_parquet(out / "artist_neighbours.parquet", index=False, compression="zstd")
    return len(edges)


def recording_languages(mbids: pd.Index, facts: Path) -> pd.Series:
    """The release language of each of these recordings ("" where none), from the facts read two
    million rows at a time: a filter listing every listened recording at once held more than four
    gigabytes on the 2026-10-15 rehearsal."""
    wanted = pa.array(mbids.to_numpy(dtype=object), type=pa.string())
    parts = []
    for batch in pq.ParquetFile(facts).iter_batches(batch_size=2_000_000, columns=["recording_mbid", "language"]):
        parts.append(batch.filter(pc.is_in(batch.column("recording_mbid"), value_set=wanted)).to_pandas())
    found = pd.concat(parts, ignore_index=True).drop_duplicates("recording_mbid").set_index("recording_mbid")["language"]
    return found.reindex(mbids).fillna("")


def language_floor(pop: pd.DataFrame, facts: Path, floor: int, at_least: int = FLOOR_MIN_LISTENERS) -> set[str]:
    """Each release language's `floor` most listened canonical recordings with at least `at_least`
    listeners: ListenBrainz's listeners are not the world's, and a threshold alone would keep a
    language as deep only as its share of them. Recordings without a language form one group."""
    return scope_sets(pop, facts, 10**12, 10**12, floor, at_least)[1]


def scope_sets(
    pop: pd.DataFrame, facts: Path, min_listeners: int, other_min: int, floor: int, at_least: int = FLOOR_MIN_LISTENERS
) -> tuple[set[str], set[str]]:
    """The recordings above their language's threshold (`min_listeners` in English, `other_min` in
    any other language or none), and each language's `floor` most listened with at least `at_least`
    listeners (language_floor), from one reading of the languages."""
    listened = pop[pop["listeners"] >= min(at_least, min_listeners, other_min)]
    df = listened[["listeners"]].assign(language=recording_languages(listened.index, facts))
    need = np.where(df["language"].to_numpy() == ENGLISH, min_listeners, other_min)
    above = set(df.index[df["listeners"].to_numpy() >= need])
    floored: set[str] = set()
    if floor > 0:
        pool = df[df["listeners"] >= at_least].sort_values("listeners", ascending=False, kind="stable")
        floored = set(pool.index[pool.groupby("language").cumcount() < floor])
    return above, floored


def build(
    sources: Sources,
    out: Path,
    min_listeners: int = MIN_LISTENERS,
    log=print,
    floor: int = LANGUAGE_FLOOR,
    other_min: int = OTHER_MIN_LISTENERS,
) -> dict:
    t0 = time.time()
    stats: dict = {}
    pop = read_popularity(sources.popularity).set_index("recording_mbid")
    history = (
        history_records(sources.matches)
        if sources.matches.exists()
        else pd.DataFrame(columns=["track_id", "canonical", "version"])
    )
    above, floored = scope_sets(pop, sources.facts, min_listeners, other_min, floor)
    scope = above | floored | set(history["canonical"])
    stats |= {
        "listened": len(pop),
        "above_threshold": len(above),
        "language_floor_added": len(floored - above),
        "scope": len(scope),
        "history_songs": len(history),
    }
    log(f"scope: {len(scope):,} canonical recordings ({len(pop):,} with listens, {len(history):,} history songs)")
    pop = pop[pop.index.isin(scope)]  # only the scope's counts are read from here on
    del above, floored

    rows = canonical_rows(sources.dump, scope).set_index("recording_mbid")
    del scope
    log(f"canonical rows: {len(rows):,}, {time.time() - t0:.0f}s")
    members = redirect_frame(set(rows.index), sources.archive, sources.redirect)
    groups = pd.concat([pd.DataFrame({"canonical": rows.index, "recording_mbid": rows.index}), members], ignore_index=True)
    del members
    log(f"groups: {len(groups):,} recordings, {time.time() - t0:.0f}s")
    facts_meta = sources.facts.with_suffix(".json")
    language_names = (
        {c: v["name"] for c, v in json.loads(facts_meta.read_text()).get("languages", {}).items() if v.get("name")}
        if facts_meta.exists()
        else {}
    )
    fams_of, labels_of, region_of = (
        families_of_artists(sources.artists, sources.genres) if sources.artists.exists() else ({}, {}, {})
    )

    # one part at a time, by the canonical MBID's first character: sixteen parts, as MBIDs are hex
    first = groups["canonical"].str[0]
    parts, counts = [], Counter()
    for part in sorted(first.unique()):
        g = groups[first == part]
        facts = pq.read_table(
            sources.facts, columns=FACT_COLUMNS, filters=[("recording_mbid", "in", sorted(set(g["recording_mbid"])))]
        ).to_pandas()
        v = versions_table(g, facts, rows["recording_name"])
        chosen = primary_versions(v)
        mine = history[history["canonical"].str[0] == part]
        extra = mine.merge(v, on=["canonical", "version"], how="inner")[v.columns].drop_duplicates(["canonical", "version"])
        records = pd.concat([chosen.assign(primary=True), extra.assign(primary=False)], ignore_index=True).drop_duplicates(
            ["canonical", "version"]
        )
        records = records.join(rows, on="canonical")
        parts.append(assemble(records, fams_of, labels_of, region_of, sources.families, pop, language_names))
        counts.update(groups=int(v["canonical"].nunique()), records=len(records), history_versions=len(extra))
        log(f"  part {part}: {len(records):,} records, {time.time() - t0:.0f}s")
    del groups, rows
    stats |= dict(counts)

    catalog = pd.concat(parts, ignore_index=True)
    del parts
    own_year = catalog["year"].to_numpy()
    parts = song_parts(catalog)
    catalog["year"] = namesake_years(catalog, parts=parts)
    catalog["song_key"] = song_keys(parts).to_numpy()
    del parts
    catalog["known"] = (catalog["year"] > 0) & (catalog["family_bits"] > 0)
    stats["dated_by_namesake"] = int((catalog["year"].to_numpy() != own_year).sum())
    log(f"years from an earlier namesake: {stats['dated_by_namesake']:,}")
    # Popularity is a percentile of listeners within the record's own language: ListenBrainz's
    # listeners are mostly English-speaking, and a percentile over all of them would rank every
    # Turkish or Japanese song below the English ones it is as loved as. The global one is kept beside it.
    known = catalog["pop_known"].to_numpy()
    listened = catalog.loc[known, ["listeners", "language_code"]]
    within = listened.groupby("language_code")["listeners"].rank(pct=True)
    popularity = np.zeros(len(catalog), dtype=np.int16)
    popularity[known] = np.ceil(within * 100).astype(np.int16).to_numpy()
    overall = np.zeros(len(catalog), dtype=np.int16)
    overall[known] = np.ceil(listened["listeners"].rank(pct=True) * 100).astype(np.int16).to_numpy()
    catalog.insert(catalog.columns.get_loc("pop_known"), "popularity", popularity)
    catalog.insert(catalog.columns.get_loc("pop_known"), "popularity_global", overall)
    catalog = catalog.sort_values(["listeners", "id"], ascending=[False, True], ignore_index=True)

    out.mkdir(parents=True, exist_ok=True)
    catalog.to_parquet(out / "catalog.parquet", index=False, compression="zstd")
    remap = history.assign(id=[record_id(c, ver) for c, ver in zip(history["canonical"], history["version"], strict=True)])
    remap["in_catalog"] = remap["id"].isin(set(catalog["id"]))
    remap[["track_id", "id", "canonical", "version", "in_catalog"]].to_parquet(out / "id_remap.parquet", index=False)
    build_fts(out / "search.sqlite", catalog, catalog["genres"].str.replace(SEP, " "))
    if sources.neighbours.exists():
        stats["neighbour_edges"] = write_neighbours(catalog, sources.neighbours, out)
    stats |= {
        "rows": len(catalog),
        "with_year": float((catalog["year"] > 0).mean()),
        "with_language": float((catalog["language"] != "").mean()),
        "with_family": float((catalog["family_bits"] > 0).mean()),
        "with_length": float((catalog["duration_ms"] > 0).mean()),
        "versions": dict(Counter(catalog["version"])),
        "history_in_catalog": float(remap["in_catalog"].mean()) if len(remap) else 0.0,
        "seconds": round(time.time() - t0),
    }
    facts_meta = sources.facts.with_suffix(".json")
    meta_out = {
        "families": sources.families,
        "min_listeners": min_listeners,
        "other_min_listeners": other_min,
        "language_floor": floor,
        "sources": {
            "facts": json.loads(facts_meta.read_text()).get("source", "") if facts_meta.exists() else "",
            "popularity": str(sources.popularity),
            "dump": sources.dump.name,
        },
        "versions": list(VERSIONS),
        "stats": stats,
    }
    (out / "catalog_meta.json").write_text(json.dumps(meta_out, indent=2, default=str) + "\n")
    log(f"wrote {len(catalog):,} records to {out} in {time.time() - t0:.0f}s")
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--min-listeners", type=int, default=MIN_LISTENERS, help="the threshold in English")
    ap.add_argument("--other-min-listeners", type=int, default=OTHER_MIN_LISTENERS, help="in any other language or none")
    ap.add_argument("--language-floor", type=int, default=LANGUAGE_FLOOR, help="each language's most listened kept")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    stats = build(
        Sources(),
        args.out,
        args.min_listeners,
        log=lambda s: print(s, flush=True),
        floor=args.language_floor,
        other_min=args.other_min_listeners,
    )
    print(json.dumps(stats, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
