"""Build the catalog from MusicBrainz: one record per song version, every field from a CC0 source.

The catalog in use comes from Spotify-derived datasets and leaves with the rebuild (docs/roadmap.md;
the discovery architecture note of 2026-09-12). This builds its successor beside it, in data/mb/,
from what scripts/extract_mb_recordings.py, fetch_listens.py and fetch_wikidata.py gathered:

  scope     the canonical recordings ListenBrainz knows at least MIN_LISTENERS listeners for, and
            every song a listener of ours has been shown, played or judged, whatever its count
  records   each canonical group split by version (caracal.versions); a group's record is its
            original version where it has one, else the canonical recording's own. A song from the
            history adds the version it maps to (a "- Live" title, the group's live version)
  fields    title and credit from the canonical dump; year and its precision, length, version and
            language from the full export; families from Wikidata's genres and scenes
            (scripts/wikidata_genres.py); listens and listeners from ListenBrainz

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
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from build_catalog import SEP, build_fts
from wikidata_genres import KEEP, SCENE_LANGUAGES, Artist, Graph, scene

from caracal.matching import _JOIN, TAKES
from caracal.mbdata import ARCHIVE, DUMP, FACTS, REDIRECT, redirect_members
from caracal.versions import VERSIONS, version_of

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = DATA / "mb"
MIN_LISTENERS = 3
# a release language as the region tag the recommender's quotas read (the old catalog's own names)
REGIONS = {
    "tur": "turkish", "ota": "turkish", "spa": "latin", "por": "brazilian", "fra": "french", "deu": "german",
    "zho": "chinese", "cmn": "chinese", "yue": "chinese", "jpn": "japanese", "hin": "indian", "pan": "indian",
    "tam": "indian", "tel": "indian", "rus": "russian", "kor": "korean", "ita": "italian", "swe": "swedish",
    "fin": "finnish", "ind": "indonesian", "fil": "filipino", "tgl": "filipino", "heb": "hebrew", "tha": "thai",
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
    families: list[str] = field(default_factory=lambda: json.loads((DATA / "catalog_meta.json").read_text())["families"])


def record_id(canonical: str, version: str) -> str:
    return "mb-" + hashlib.sha1(f"{canonical}/{version}".encode()).hexdigest()[:16]


def read_popularity(path: Path) -> pd.DataFrame:
    """recording_mbid, listens, listeners; a fetch still running is read from its CSV."""
    if path.suffix == ".parquet" and path.exists():
        return pd.read_parquet(path)
    csv_path = path.with_suffix(".csv")
    df = pd.read_csv(csv_path, usecols=["recording_mbid", "listens", "listeners"], dtype={"recording_mbid": str})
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


def versions_table(groups: pd.DataFrame, facts: pd.DataFrame) -> pd.DataFrame:
    """One row per (canonical, version): the representative recording, its length and language, the
    version's earliest release (bootlegs only where nothing else is dated) and its release count."""
    f = groups.merge(facts, on="recording_mbid", how="inner")
    f["version"] = classify(f)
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


def families_of_artists(artists_path: Path, genres_path: Path, keep: str = "half") -> tuple[dict, dict]:
    """(per artist MBID its families, per artist MBID its genre labels), from fetch_wikidata.py's files."""
    g = pq.read_table(genres_path).to_pandas()
    graph = Graph(
        labels=dict(zip(g["qid"], g["label"], strict=True)),
        parents={q: list(p) for q, p in zip(g["qid"], g["parents"], strict=True)},
    )
    a = pq.read_table(artists_path).to_pandas()
    fams, labels = {}, {}
    for mbid, genres, countries in zip(a["artist_mbid"], a["genres"], a["countries"], strict=True):
        artist = Artist(set(genres), set(countries))
        named = Counter(f for q in artist.genres for f in graph.families(q)[0])
        top = max(named.values(), default=0)
        fams[mbid] = frozenset(f for f, n in named.items() if KEEP[keep](n, top)) | scene(artist.countries)
        labels[mbid] = [graph.labels.get(q, "") for q in sorted(artist.genres) if graph.labels.get(q)]
    return fams, labels


def build(sources: Sources, out: Path, min_listeners: int = MIN_LISTENERS, log=print) -> dict:
    t0 = time.time()
    stats: dict = {}
    pop = read_popularity(sources.popularity)
    history = (
        history_records(sources.matches)
        if sources.matches.exists()
        else pd.DataFrame(columns=["track_id", "canonical", "version"])
    )
    scope = set(pop.loc[pop["listeners"] >= min_listeners, "recording_mbid"]) | set(history["canonical"])
    stats |= {"listened": len(pop), "scope": len(scope), "history_songs": len(history)}
    log(f"scope: {len(scope):,} canonical recordings ({len(pop):,} with listens, {len(history):,} history songs)")

    rows = canonical_rows(sources.dump, scope)
    log(f"canonical rows: {len(rows):,}, {time.time() - t0:.0f}s")
    members = redirect_members(set(rows["recording_mbid"]), sources.archive, sources.redirect)
    groups = pd.concat(
        [
            pd.DataFrame({"canonical": rows["recording_mbid"], "recording_mbid": rows["recording_mbid"]}),
            pd.DataFrame([(c, m) for c, ms in members.items() for m in ms], columns=["canonical", "recording_mbid"]),
        ],
        ignore_index=True,
    )
    cols = [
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
    facts = pq.read_table(
        sources.facts, columns=cols, filters=[("recording_mbid", "in", sorted(set(groups["recording_mbid"])))]
    ).to_pandas()
    log(f"groups: {len(groups):,} recordings, facts for {len(facts):,}, {time.time() - t0:.0f}s")

    v = versions_table(groups, facts)
    chosen = primary_versions(v)
    extra = history.merge(v, on=["canonical", "version"], how="inner")[v.columns].drop_duplicates(["canonical", "version"])
    records = pd.concat([chosen, extra], ignore_index=True).drop_duplicates(["canonical", "version"])
    stats |= {"groups": int(v["canonical"].nunique()), "records": len(records), "history_versions": len(extra)}
    log(f"records: {len(records):,} ({len(extra):,} added for the history), {time.time() - t0:.0f}s")

    meta = rows.set_index("recording_mbid")
    records = records.join(meta, on="canonical")
    records["artist_list"] = records["artist_mbids"].str.split(",").map(lambda xs: [x.strip() for x in xs if x.strip()])
    records["names"] = [
        split_credit(c, len(a)) for c, a in zip(records["artist_credit_name"], records["artist_list"], strict=True)
    ]

    fams_of, labels_of = families_of_artists(sources.artists, sources.genres) if sources.artists.exists() else ({}, {})
    fam_index = {f: i for i, f in enumerate(sources.families)}
    bits, genres_text = [], []
    for artists, language in zip(records["artist_list"], records["language"], strict=True):
        fams = set().union(*(fams_of.get(a, frozenset()) for a in artists))
        if language in SCENE_LANGUAGES:
            fams.add(SCENE_LANGUAGES[language])
        bits.append(sum(1 << fam_index[f] for f in fams if f in fam_index))
        seen = list(dict.fromkeys(label for a in artists for label in labels_of.get(a, [])))
        genres_text.append(seen[:6])

    listeners = records["canonical"].map(pop.set_index("recording_mbid")["listeners"]).fillna(0).astype(np.int64)
    listens = records["canonical"].map(pop.set_index("recording_mbid")["listens"]).fillna(0).astype(np.int64)
    known = listeners > 0
    popularity = np.zeros(len(records), dtype=np.float32)
    popularity[known.to_numpy()] = (listeners[known].rank(pct=True) * 100).round(1).to_numpy()

    catalog = pd.DataFrame(
        {
            "id": [record_id(c, ver) for c, ver in zip(records["canonical"], records["version"], strict=True)],
            "name": records["recording_name"],
            "artists": records["names"].map(SEP.join),
            "primary_artist": records["names"].map(lambda xs: xs[0] if xs else ""),
            "artist_mbids": records["artist_list"].map(SEP.join),
            "year": (records["first_date"] // 10000).astype(np.int32),
            "date": records["first_date"].astype(np.int64),
            "date_precision": records["first_date"].map(precision),
            "duration_ms": records["length_ms"].fillna(0).astype(np.int64),
            "version": records["version"],
            "language": records["language"].fillna(""),
            "language_share": records["language_share"].fillna(0).astype(np.int16),
            "genres": genres_text,
            "family_bits": np.array(bits, dtype=np.int32),
            "region": records["language"].map(REGIONS).fillna(""),
            "popularity": popularity,
            "pop_known": known.to_numpy(),
            "listens": listens.to_numpy(),
            "listeners": listeners.to_numpy(),
            "known": True,
            "explicit": False,
            "explicit_known": False,
            "has_features": False,
            "canonical_mbid": records["canonical"],
            "recording_mbid": records["representative"],
            "release_mbid": records["release_mbid"],
            "release_name": records["release_name"],
            "recordings": records["recordings"].astype(np.int32),
            "releases": records["releases"].astype(np.int32),
        }
    ).sort_values(["listeners", "id"], ascending=[False, True], ignore_index=True)

    out.mkdir(parents=True, exist_ok=True)
    catalog.to_parquet(out / "catalog.parquet", index=False, compression="zstd")
    remap = history.assign(id=[record_id(c, ver) for c, ver in zip(history["canonical"], history["version"], strict=True)])
    remap["in_catalog"] = remap["id"].isin(set(catalog["id"]))
    remap[["track_id", "id", "canonical", "version", "in_catalog"]].to_parquet(out / "id_remap.parquet", index=False)
    build_fts(out / "search.sqlite", catalog, catalog["genres"].map(" ".join))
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
    meta_out = {
        "families": sources.families,
        "min_listeners": min_listeners,
        "sources": {
            "facts": json.loads(sources.facts.with_suffix(".json").read_text()).get("source", "")
            if sources.facts.with_suffix(".json").exists()
            else "",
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
    ap.add_argument("--min-listeners", type=int, default=MIN_LISTENERS)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    stats = build(Sources(), args.out, args.min_listeners, log=lambda s: print(s, flush=True))
    print(json.dumps(stats, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
