"""Co-listening neighbours from ListenBrainz for every artist of the rebuilt catalog.

The discovery note of 2026-09-12 adds a co-listening term to the scorer (W_COLISTEN): artists whose
listeners also listen to the artists a listener liked. ListenBrainz's labs API answers it from
listening sessions, and on 2026-09-12 its artist-level session algorithm (ALGORITHM below) covered
56.7 % of matched songs with a family purity of 0.705, against 0.480 for CLAP audio. One request asks
up to BATCH artists; each comes back with up to fifty neighbours and a score.

Artists come from data/mb/catalog.parquet (scripts/build_mb_catalog.py). The run resumes: the
artists already asked are listed in neighbours.asked beside the answers (neighbours.csv), and at the
end both become data/raw/listenbrainz/artist_neighbours.parquet (artist_mbid, neighbour_mbid, score),
and the edges between the catalog's own artists are written beside the catalog for the app.

Usage: uv run python scripts/fetch_neighbours.py [--catalog data/mb/catalog.parquet]
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = DATA / "raw" / "listenbrainz"
API = "https://labs.api.listenbrainz.org/similar-artists/json"
ALGORITHM = "session_based_days_9000_session_300_contribution_5_threshold_15_limit_50_skip_30"
UA = "Caracal/0.1 ( https://github.com/AtakanKeser/caracal )"
BATCH = 500
MIN_INTERVAL_S = 1.0
SEP = "\x1f"


def catalog_artists(catalog: Path) -> list[str]:
    """Every artist the catalog credits, the most listened records' first."""
    df = pd.read_parquet(catalog, columns=["artist_mbids", "listeners"]).sort_values("listeners", ascending=False)
    return list(dict.fromkeys(a for joined in df["artist_mbids"] for a in joined.split(SEP) if a))


def client() -> httpx.Client:
    # IPv4 only: a new connection that tried IPv6 first hung for a full minute (fetch_listens.py)
    return httpx.Client(
        timeout=httpx.Timeout(120.0, connect=10.0),
        transport=httpx.HTTPTransport(local_address="0.0.0.0", retries=2),
        headers={"User-Agent": UA},
    )


def ask(http: httpx.Client, artists: list[str]) -> list[dict]:
    for attempt in range(8):
        try:
            r = http.post(API, json=[{"artist_mbids": artists, "algorithm": ALGORITHM}])
        except httpx.HTTPError:
            r = None
        if r is not None and r.status_code == 200:
            return r.json()
        time.sleep(min(300, 5 * 2**attempt))
    raise SystemExit("ListenBrainz labs kept failing; run again to resume")


def fetch(artists: list[str], out: Path, http: httpx.Client, size: int = BATCH, log=print) -> int:
    out.mkdir(parents=True, exist_ok=True)
    rows, asked_path = out / "neighbours.csv", out / "neighbours.asked"
    asked = set(asked_path.read_text().split()) if asked_path.exists() else set()
    if not rows.exists():
        rows.write_text("artist_mbid,neighbour_mbid,score\n")
    todo = [a for a in artists if a not in asked]
    last, done = 0.0, 0
    for i in range(0, len(todo), size):
        batch = todo[i : i + size]
        time.sleep(max(0.0, MIN_INTERVAL_S - (time.time() - last)))
        last = time.time()
        answer = ask(http, batch)
        with rows.open("a", newline="") as fh:
            w = csv.writer(fh)
            for x in answer:
                if x.get("reference_mbid") and x.get("artist_mbid"):
                    w.writerow([x["reference_mbid"], x["artist_mbid"], x.get("score") or 0])
        with asked_path.open("a") as fh:
            fh.write("\n".join(batch) + "\n")
        done += len(batch)
        if (i // size) % 50 == 0:
            log(f"  {done:,} of {len(todo):,} artists asked")
    return done


def finish(out: Path) -> dict:
    df = pd.read_csv(out / "neighbours.csv", dtype={"artist_mbid": str, "neighbour_mbid": str})
    df = df.drop_duplicates(["artist_mbid", "neighbour_mbid"], keep="last")
    df.to_parquet(out / "artist_neighbours.parquet", index=False, compression="zstd")
    asked = len(set((out / "neighbours.asked").read_text().split()))
    manifest = {
        "asked": datetime.now(UTC).strftime("%Y-%m-%d"),
        "source": API,
        "algorithm": ALGORITHM,
        "artists_asked": asked,
        "artists_answered": int(df["artist_mbid"].nunique()),
        "edges": len(df),
    }
    (out / "artist_neighbours.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--catalog", type=Path, default=DATA / "mb" / "catalog.parquet")
    args = ap.parse_args()
    artists = catalog_artists(args.catalog)
    print(f"{len(artists):,} artists in {args.catalog}", flush=True)
    fetch(artists, OUT, client(), log=lambda s: print(s, flush=True))
    print(json.dumps(finish(OUT), indent=2), flush=True)
    from build_mb_catalog import write_neighbours

    kept = write_neighbours(
        pd.read_parquet(args.catalog, columns=["artist_mbids"]), OUT / "artist_neighbours.parquet", args.catalog.parent
    )
    print(f"{kept:,} edges between the catalog's artists -> {args.catalog.parent / 'artist_neighbours.parquet'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
