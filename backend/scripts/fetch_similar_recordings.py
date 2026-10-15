"""Song-level co-listening from ListenBrainz for the rebuilt catalog's records.

The rebuilt catalog has no audio, and artist co-listening (fetch_neighbours.py) cannot tell one of
an artist's songs from another. ListenBrainz's labs API answers, for a recording, the recordings
its listeners play in the same sessions. Of its algorithms, a pilot on 1,087 records stratified by
listeners and language (2026-10-15) chose the nine-thousand-day one (ALGORITHM): 16.4 % of the
records had neighbours, 94 % of the neighbours were records of ours, and 85.9 % shared a genre
family with the record they were asked for (46.7 % shuffled), against 12.8 %, 4.7 % and 0.5 %
coverage for the others. Coverage follows listeners: 74 % of records with 10,000 or more, 15 % from
1,000, 2 to 5 % below, so MIN_LISTENERS keeps the asking to where the answers are.

One recording a request (fetch_neighbours.py says why: a list's rows come back attributed to the
wrong references), WORKERS at a time; each comes back with up to a hundred neighbours and a score.
The pilot's figures above were measured on lists of a hundred and wait to be measured again. The
run resumes: the recordings asked are listed in
similar_recordings.asked beside the answers (similar_recordings.csv), and at the end both become
data/raw/listenbrainz/similar_recordings.parquet (reference_mbid, recording_mbid, score), and the
edges between the catalog's own records are written beside it as recording_neighbours.parquet
(id, neighbour_id, score), each canonical recording standing for the record that carries its
listeners.

Usage: uv run python scripts/fetch_similar_recordings.py [--catalog data/mb/catalog.parquet] [--min-listeners N]
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pandas as pd
from fetch_neighbours import WORKERS, ask_each, client

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = DATA / "raw" / "listenbrainz"
API = "https://labs.api.listenbrainz.org/similar-recordings/json"
ALGORITHM = "session_based_days_9000_session_300_contribution_5_threshold_15_limit_50_skip_30"
MIN_LISTENERS = 1_000


def catalog_recordings(catalog: Path, min_listeners: int = MIN_LISTENERS) -> list[str]:
    """The canonical recordings of the catalog's records with at least `min_listeners`, most listened first."""
    df = pd.read_parquet(catalog, columns=["canonical_mbid", "listeners"])
    df = df[df["listeners"] >= min_listeners].sort_values("listeners", ascending=False)
    return list(dict.fromkeys(df["canonical_mbid"]))


def fetch(recordings: list[str], out: Path, http: httpx.Client, workers: int = WORKERS, log=print) -> int:
    out.mkdir(parents=True, exist_ok=True)
    rows, asked_path = out / "similar_recordings.csv", out / "similar_recordings.asked"
    asked = set(asked_path.read_text().split()) if asked_path.exists() else set()
    if not rows.exists():
        rows.write_text("reference_mbid,recording_mbid,score\n")
    todo = [r for r in recordings if r not in asked]
    return ask_each(http, API, "recording_mbids", "recording_mbid", todo, rows, asked_path, workers, log)


def finish(out: Path) -> dict:
    df = pd.read_csv(  # a run stopped mid-write may leave half a line at the end
        out / "similar_recordings.csv", dtype={"reference_mbid": str, "recording_mbid": str}, on_bad_lines="skip"
    ).dropna()
    df = df.drop_duplicates(["reference_mbid", "recording_mbid"], keep="last")
    df.to_parquet(out / "similar_recordings.parquet", index=False, compression="zstd")
    asked = len(set((out / "similar_recordings.asked").read_text().split()))
    manifest = {
        "asked": datetime.now(UTC).strftime("%Y-%m-%d"),
        "source": API,
        "algorithm": ALGORITHM,
        "recordings_asked": asked,
        "recordings_answered": int(df["reference_mbid"].nunique()),
        "edges": len(df),
    }
    (out / "similar_recordings.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def write_song_neighbours(catalog: pd.DataFrame, edges: Path, out: Path) -> int:
    """The edges between the catalog's own records, beside the catalog, for the scorer's song-level
    co-listening term. A canonical recording stands for its record with the most listeners (the
    version its group's listeners were counted on). Returns the edges written."""
    primary = catalog.sort_values("listeners", ascending=False).drop_duplicates("canonical_mbid")
    record_of = primary.set_index("canonical_mbid")["id"]
    df = pd.read_parquet(edges)
    df = df.assign(id=df["reference_mbid"].map(record_of), neighbour_id=df["recording_mbid"].map(record_of)).dropna()
    df = df[df["id"] != df["neighbour_id"]][["id", "neighbour_id", "score"]]
    df["score"] = df["score"].astype("int32")
    df.to_parquet(out / "recording_neighbours.parquet", index=False, compression="zstd")
    return len(df)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--catalog", type=Path, default=DATA / "mb" / "catalog.parquet")
    ap.add_argument("--min-listeners", type=int, default=MIN_LISTENERS)
    args = ap.parse_args()
    recordings = catalog_recordings(args.catalog, args.min_listeners)
    print(f"{len(recordings):,} canonical recordings with {args.min_listeners:,} listeners or more in {args.catalog}", flush=True)
    fetch(recordings, OUT, client(), log=lambda s: print(s, flush=True))
    print(json.dumps(finish(OUT), indent=2), flush=True)
    catalog = pd.read_parquet(args.catalog, columns=["id", "canonical_mbid", "listeners"])
    kept = write_song_neighbours(catalog, OUT / "similar_recordings.parquet", args.catalog.parent)
    print(f"{kept:,} edges between the catalog's records -> {args.catalog.parent / 'recording_neighbours.parquet'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
