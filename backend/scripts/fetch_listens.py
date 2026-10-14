"""Listen and listener counts from ListenBrainz for every canonical MusicBrainz recording.

The rebuilt catalog takes its popularity from ListenBrainz (CC0) instead of Spotify: how often a
recording was listened to and by how many people (docs/roadmap.md; the discovery architecture note
of 2026-09-12 names this script). ListenBrainz maps listens onto MusicBrainz's canonical recordings,
so every recording of the canonical dump is asked, a thousand at a time (the API's most), and under
its rate limit (the X-RateLimit headers; 30 requests in 10 s on 2026-10-15). 32 million recordings
take about six hours.

The run resumes where it stopped. Answers are appended to data/raw/listenbrainz/popularity.csv batch
by batch, and popularity.progress holds the last batch done, so no batch is asked twice. Only
recordings with listens are kept. At the end the CSV becomes popularity.parquet (recording_mbid,
listens, listeners), with popularity.json beside it: when it was asked and what came back.

Usage: uv run python scripts/fetch_listens.py [--limit BATCHES]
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
import pyarrow as pa
import pyarrow.parquet as pq

from caracal.mbdata import DUMP

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "raw" / "listenbrainz"
API = "https://api.listenbrainz.org/1/popularity/recording"
UA = "Caracal/0.1 ( https://github.com/AtakanKeser/caracal )"
BATCH = 1000
MIN_INTERVAL_S = 0.4  # at most two and a half requests a second, under the 30-in-10 s the API allows
WORKERS = 2  # requests in flight; one at a time waits on the answer more than on the limit
GIVE_UP_AFTER = 30  # failures in a row; the next run starts from the last batch done


def batches(dump: Path, size: int = BATCH):
    """(batch number, recording MBIDs) in the dump's order, which every run reads the same way."""
    n, pending = 0, []
    for chunk in pd.read_csv(dump, usecols=["recording_mbid"], dtype=str, chunksize=1_000_000):
        for mbid in chunk["recording_mbid"].dropna():
            pending.append(mbid)
            if len(pending) == size:
                yield n, pending
                n, pending = n + 1, []
    if pending:
        yield n, pending


class Client:
    """POSTs to the popularity endpoint, paced by the limit the API reports, from several threads."""

    def __init__(self, http: httpx.Client | None = None, min_interval: float = MIN_INTERVAL_S):
        # IPv4 only: a new connection that tried IPv6 first hung for a full minute before falling back
        self.http = http or httpx.Client(
            timeout=httpx.Timeout(60.0, connect=10.0),
            transport=httpx.HTTPTransport(local_address="0.0.0.0", retries=2),
            headers={"User-Agent": UA},
        )
        self.min_interval = min_interval
        self.last = 0.0
        self.lock = threading.Lock()

    def _pace(self) -> None:
        with self.lock:
            time.sleep(max(0.0, self.min_interval - (time.time() - self.last)))
            self.last = time.time()

    def ask(self, mbids: list[str]) -> list[dict]:
        failures = 0
        while True:
            self._pace()
            try:
                r = self.http.post(API, json={"recording_mbids": mbids})
            except httpx.HTTPError:
                r = None
            if r is not None and r.status_code == 200:
                if int(r.headers.get("X-RateLimit-Remaining", 10)) <= 2:
                    time.sleep(float(r.headers.get("X-RateLimit-Reset-In", 1)) + 0.5)
                return r.json()
            failures += 1
            if failures >= GIVE_UP_AFTER:
                status = r.status_code if r is not None else "no answer"
                raise SystemExit(f"ListenBrainz kept failing ({status}); run again to resume")
            wait = float(r.headers.get("X-RateLimit-Reset-In", 0) or 0) if r is not None and r.status_code == 429 else 0
            time.sleep(wait + min(300, 2**failures))


def fetch(
    dump: Path, out: Path, client: Client, limit: int | None = None, log=print, size: int = BATCH, workers: int = WORKERS
) -> int:
    """Ask every batch not yet done, `workers` at a time, written in order; returns how many this run asked."""
    out.mkdir(parents=True, exist_ok=True)
    rows, progress = out / "popularity.csv", out / "popularity.progress"
    done = int(progress.read_text()) if progress.exists() else -1
    if not rows.exists():
        rows.write_text("batch,recording_mbid,listens,listeners\n")
    asked, t0 = 0, time.time()

    def write(group: list[tuple[int, list[dict]]]) -> None:
        with rows.open("a", newline="") as fh:
            w = csv.writer(fh)
            for n, answer in group:
                for a in answer:
                    if a.get("total_listen_count"):
                        w.writerow([n, a["recording_mbid"], a["total_listen_count"], a.get("total_user_count") or 0])
        progress.write_text(str(group[-1][0]))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending: list[tuple[int, list[str]]] = []
        for n, mbids in batches(dump, size):
            if n <= done:
                continue
            if limit is not None and asked + len(pending) >= limit:
                break
            pending.append((n, mbids))
            if len(pending) == workers:
                write(list(zip([p[0] for p in pending], pool.map(client.ask, [p[1] for p in pending]), strict=True)))
                asked += len(pending)
                pending = []
                if asked % 500 < workers:
                    log(f"  batch {n:,}: {asked:,} this run, {asked / (time.time() - t0):.2f}/s")
        if pending:
            write(list(zip([p[0] for p in pending], pool.map(client.ask, [p[1] for p in pending]), strict=True)))
            asked += len(pending)
    return asked


def finish(out: Path, dump: Path) -> dict:
    df = pd.read_csv(out / "popularity.csv", dtype={"recording_mbid": str})
    df = df.drop_duplicates("recording_mbid", keep="last")
    table = pa.table(
        {
            "recording_mbid": df["recording_mbid"].to_numpy(),
            "listens": df["listens"].astype("int64").to_numpy(),
            "listeners": df["listeners"].astype("int64").to_numpy(),
        }
    )
    pq.write_table(table, out / "popularity.parquet", compression="zstd")
    manifest = {
        "asked": datetime.now(UTC).strftime("%Y-%m-%d"),
        "source": API,
        "dump": dump.name,
        "batches": int((out / "popularity.progress").read_text()) + 1,
        "recordings_with_listens": len(df),
        "listens": int(df["listens"].sum()),
    }
    (out / "popularity.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--limit", type=int, help="ask at most this many batches, then stop (resume later)")
    args = ap.parse_args()
    if not DUMP.exists():
        raise SystemExit(f"missing {DUMP}: download the MusicBrainz canonical dump first")
    asked = fetch(DUMP, OUT, Client(), args.limit, log=lambda s: print(s, flush=True))
    print(f"asked {asked:,} batches this run", flush=True)
    if args.limit is None or asked < args.limit:
        print(json.dumps(finish(OUT, DUMP), indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
