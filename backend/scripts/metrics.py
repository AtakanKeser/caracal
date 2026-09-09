"""What became of the recommendations? Daily counts and outcome rates from the event log.

Every queue slot is an impression (table `recommendations`); feedback and plays are what listeners
did. An impression's outcome is the strongest event on the same profile and track within a day of
it: dislike > like > complete > skip > play > nothing. Being queued is not being heard, so slots
without an event are reported as "not heard", never as negatives.

Usage: uv run --directory backend python scripts/metrics.py [--days 14] [--db ../data/caracal.sqlite3]
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RANK = {"dislike": 5, "like": 4, "complete": 3, "skip": 2, "play": 1}
OUTCOMES = ["heard", "skip", "complete", "like", "dislike"]


def load(db: Path, since: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
        recs = pd.read_sql_query(
            "SELECT profile_id, queue_id, position, track_id, source, explore, created_at FROM recommendations "
            "WHERE created_at >= ?",
            con,
            params=(since,),
            parse_dates=["created_at"],
        )
        fb = pd.read_sql_query(
            "SELECT profile_id, track_id, kind, progress, created_at AS at FROM feedback WHERE created_at >= ?",
            con,
            params=(since,),
            parse_dates=["at"],
        )
        plays = pd.read_sql_query(
            "SELECT profile_id, track_id, started_at AS at FROM plays WHERE started_at >= ?",
            con,
            params=(since,),
            parse_dates=["at"],
        )
    plays["kind"] = "play"
    plays["progress"] = None
    return recs, pd.concat([fb, plays], ignore_index=True)


def outcomes(recs: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """The strongest event within a day after each impression, on the same profile and track."""
    by_key = {k: g.sort_values("at") for k, g in events.groupby(["profile_id", "track_id"])} if len(events) else {}
    kinds: list[str] = []
    for r in recs.itertuples():
        g = by_key.get((r.profile_id, r.track_id))
        kind = "none"
        if g is not None:
            window = g[(g["at"] >= r.created_at) & (g["at"] <= r.created_at + pd.Timedelta(days=1))]
            if len(window):
                kind = str(window.iloc[window["kind"].map(RANK).fillna(0).to_numpy().argmax()]["kind"])
        kinds.append(kind)
    out = recs.copy()
    out["outcome"] = kinds
    return out


def _rate(grp: pd.DataFrame, kind: str, heard: int) -> str:
    return f"{int((grp['outcome'] == kind).sum()) / heard:.0%}" if heard else "–"


def report(df: pd.DataFrame, by: str) -> None:
    print(f"\n| {by} | impressions | heard | skip | complete | like | dislike |\n|---|---|---|---|---|---|---|")
    for key, grp in df.groupby(by, sort=True):
        n = len(grp)
        heard = int((grp["outcome"] != "none").sum())
        rates = " | ".join(_rate(grp, k, heard) for k in ("skip", "complete", "like", "dislike"))
        print(f"| {key} | {n} | {heard} ({heard / n:.0%}) | {rates} |")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "caracal.sqlite3")
    args = ap.parse_args()
    since = (date.today() - timedelta(days=args.days)).isoformat()
    try:
        recs, events = load(args.db, since)
    except pd.errors.DatabaseError as exc:
        print(f"no event log yet ({exc})")
        return 0
    print(f"since {since}: {len(recs):,} impressions in {recs['queue_id'].nunique():,} queues, {len(events):,} listening events")
    if recs.empty:
        return 0
    df = outcomes(recs, events)
    df["day"] = df["created_at"].dt.date
    df["slot"] = df["explore"].astype(bool).map({False: "regular", True: "discovery"})
    report(df, "day")
    report(df, "source")
    report(df, "slot")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
