"""Co-listening neighbours from ListenBrainz for every artist of the rebuilt catalog.

The discovery note of 2026-09-12 adds a co-listening term to the scorer (W_COLISTEN): artists whose
listeners also listen to the artists a listener liked. ListenBrainz's labs API answers it from
listening sessions, and on 2026-09-12 its artist-level session algorithm (ALGORITHM below) covered
56.7 % of matched songs with a family purity of 0.705, against 0.480 for CLAP audio.

One artist a request. The API takes a list, but it attributes a list's rows to the wrong artists: on
2026-10-15, a hundred popular artists asked together came back as 9,857 rows naming only 1,507
distinct artist-neighbour pairs, 2,217 of them on one artist; asked one at a time, the same 9,857
rows were 9,857 pairs, a hundred neighbours each. Everything fetched in lists before that day was
set aside (data/raw/listenbrainz/batched-misattributed/). WORKERS requests are in flight at once,
started at least MIN_GAP_S apart.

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
import threading
import time
from concurrent.futures import ThreadPoolExecutor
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
WORKERS = 4
MIN_GAP_S = 0.06  # between request starts, across the workers: about sixteen a second at most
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


def ask_one(http: httpx.Client, api: str, field: str, mbid: str) -> list[dict]:
    """One reference's neighbours: a request naming only it, so every row is its own."""
    for attempt in range(8):
        try:
            r = http.post(api, json=[{field: [mbid], "algorithm": ALGORITHM}])
        except httpx.HTTPError:
            r = None
        if r is not None and r.status_code == 200:
            return [x for x in r.json() if x.get("reference_mbid") == mbid]
        time.sleep(min(300, 5 * 2**attempt))
    raise SystemExit("ListenBrainz labs kept failing; run again to resume")


def ask_each(
    http: httpx.Client,
    api: str,
    field: str,
    neighbour_field: str,
    todo: list[str],
    rows: Path,
    asked_path: Path,
    workers: int = WORKERS,
    log=print,
) -> int:
    """Ask every reference in `todo` by itself, WORKERS at a time; each answer's rows are appended to
    `rows` before the reference is added to `asked_path`, so a stopped run loses nothing it wrote."""
    gate, next_start = threading.Lock(), [0.0]

    def work(mbid: str) -> tuple[str, list[dict]]:
        with gate:  # spaced across the workers, not per worker
            wait = next_start[0] - time.time()
            next_start[0] = max(next_start[0], time.time()) + MIN_GAP_S
        if wait > 0:
            time.sleep(wait)
        return mbid, ask_one(http, api, field, mbid)

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool, rows.open("a", newline="") as fh, asked_path.open("a") as asked:
        w = csv.writer(fh)
        for start in range(0, len(todo), 2000):  # map queues all it is given: a slice at a time
            for mbid, answer in pool.map(work, todo[start : start + 2000]):
                for x in answer:
                    if x.get(neighbour_field):
                        w.writerow([mbid, x[neighbour_field], x.get("score") or 0])
                fh.flush()
                asked.write(mbid + "\n")
                asked.flush()
                done += 1
                if done % 5000 == 0:
                    log(f"  {done:,} of {len(todo):,} asked")
    return done


def fetch(artists: list[str], out: Path, http: httpx.Client, workers: int = WORKERS, log=print) -> int:
    out.mkdir(parents=True, exist_ok=True)
    rows, asked_path = out / "neighbours.csv", out / "neighbours.asked"
    asked = set(asked_path.read_text().split()) if asked_path.exists() else set()
    if not rows.exists():
        rows.write_text("artist_mbid,neighbour_mbid,score\n")
    todo = [a for a in artists if a not in asked]
    return ask_each(http, API, "artist_mbids", "artist_mbid", todo, rows, asked_path, workers, log)


def finish(out: Path) -> dict:
    df = pd.read_csv(  # a run stopped mid-write may leave half a line at the end
        out / "neighbours.csv", dtype={"artist_mbid": str, "neighbour_mbid": str}, on_bad_lines="skip"
    ).dropna()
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
