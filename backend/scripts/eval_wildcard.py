"""Did the scorer know what the listener would like, on the songs chance put in front of them?

Every slot but one is the scorer's own choice, so how those songs fare mostly measures the scorer
agreeing with itself (docs/evals.md, 2026-09-12: 79.6 % of first-time plays were songs it had already
queued). The wildcard is the exception: a song drawn uniformly from the scorer's WILDCARD_DEPTH best
that it did *not* pick, logged with the rank the scorer gave it and the chance it had
(caracal.recommender). Whether such a song was kept or skipped is the listener's verdict on a song
the scorer did not choose, so if the scorer has learned anything, the kept ones sit higher in its
ranking than the skipped ones.

The number is an AUC: the chance that a kept wildcard was ranked above a skipped one. 0.5 is a scorer
that knows nothing about this listener beyond what put a song in its top WILDCARD_DEPTH at all; 1.0
ranks every kept song above every skipped one. Popularity is scored the same way beside it, on the
same songs, as the bar to clear.

A verdict comes from the feedback rows that carry the wildcard's recommendation_id, so it belongs to
the slot that earned it. A like or a completion is kept, a skip or a dislike is not, and the stronger
word wins when there are several; a wildcard nobody reached has no verdict and is left out. The
interval resamples listeners, not verdicts, because one listener can own most of them.

Usage: uv run python scripts/eval_wildcard.py [--db PATH]
"""

from __future__ import annotations

import argparse
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
MIN_VERDICTS, MIN_EACH = 30, 5  # below these the script reports counts, not a rate
BOOTSTRAP = 2000


def verdict(kinds: list[str]) -> int | None:
    """1 kept, 0 not kept, None when nothing said either. A dislike or a like outranks a completion or
    a skip, whatever the order: pressing a button is a clearer word than letting a song run out."""
    if "dislike" in kinds:
        return 0
    if "like" in kinds:
        return 1
    for kind in reversed(kinds):
        if kind in ("complete", "skip"):
            return 1 if kind == "complete" else 0
    return None


def load(db: Path) -> tuple[list[tuple[str, str, int, int]], int, int]:
    """(profile, track, score rank, kept) for every wildcard with a verdict; plus how many were shown,
    and to how many listeners."""
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
        recs = {r[1] for r in con.execute("PRAGMA table_info(recommendations)")}
        fb = {r[1] for r in con.execute("PRAGMA table_info(feedback)")}
        if not {"explore_kind", "score_rank"} <= recs or "recommendation_id" not in fb:
            return [], 0, 0  # the database predates the wildcard; the backend migrates it on start
        shown, listeners = con.execute(
            "SELECT COUNT(*), COUNT(DISTINCT profile_id) FROM recommendations WHERE explore_kind = 'wildcard'"
        ).fetchone()
        joined = con.execute(
            """SELECT r.id, r.profile_id, r.track_id, r.score_rank, f.kind
               FROM recommendations r JOIN feedback f ON f.recommendation_id = r.id
               WHERE r.explore_kind = 'wildcard' AND r.score_rank IS NOT NULL
               ORDER BY r.id, f.id"""
        ).fetchall()
    kinds: dict[int, list[str]] = defaultdict(list)
    meta: dict[int, tuple[str, str, int]] = {}
    for rid, pid, tid, rank, kind in joined:
        kinds[rid].append(kind)
        meta[rid] = (pid, tid, int(rank))
    rows = [(*meta[rid], v) for rid, ks in kinds.items() if (v := verdict(ks)) is not None]
    return rows, int(shown or 0), int(listeners or 0)


def auc(score: np.ndarray, kept: np.ndarray) -> float | None:
    """P(a kept song outscores a skipped one), ties counted half; None without both kinds."""
    pos, neg = score[kept == 1], score[kept == 0]
    if not len(pos) or not len(neg):
        return None
    greater = np.count_nonzero(pos[:, None] > neg[None, :])
    ties = np.count_nonzero(pos[:, None] == neg[None, :])
    return float((greater + 0.5 * ties) / (len(pos) * len(neg)))


def summarize(rows: list[tuple[str, str, int, int]], popularity: dict[str, float] | None = None, seed: int = 0) -> dict:
    """The AUC of the scorer's rank and of popularity, each with an interval over listeners."""
    kept = np.array([r[3] for r in rows], dtype="int8")
    out: dict = {"verdicts": len(rows), "kept": int(kept.sum()), "not_kept": int(len(kept) - kept.sum())}
    out["listeners"] = len({r[0] for r in rows})
    out["readable"] = out["verdicts"] >= MIN_VERDICTS and min(out["kept"], out["not_kept"]) >= MIN_EACH
    columns = {"scorer": lambda rs: np.array([-r[2] for r in rs], dtype="float64")}
    if popularity is not None:
        columns["popularity"] = lambda rs: np.array([popularity.get(r[1], 0.0) for r in rs], dtype="float64")
    by_listener: dict[str, list] = defaultdict(list)
    for r in rows:
        by_listener[r[0]].append(r)
    ids = list(by_listener)
    rng = np.random.default_rng(seed)
    for name, value in columns.items():
        point = auc(value(rows), kept) if rows else None
        draws = []
        for _ in range(BOOTSTRAP if len(ids) > 1 and point is not None else 0):
            sample = [r for j in rng.integers(len(ids), size=len(ids)) for r in by_listener[ids[j]]]
            got = auc(value(sample), np.array([r[3] for r in sample], dtype="int8"))
            if got is not None:
                draws.append(got)
        ci = (float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))) if draws else None
        out[name] = {"auc": point, "ci": ci}
    return out


def popularity_of(track_ids: set[str]) -> dict[str, float] | None:
    path = ROOT / "data" / "catalog.parquet"
    if not track_ids or not path.exists():
        return None
    import pandas as pd

    df = pd.read_parquet(path, columns=["id", "popularity"])
    df = df[df["id"].isin(track_ids)]
    return dict(zip(df["id"], df["popularity"].astype("float64"), strict=True))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "caracal.sqlite3")
    args = ap.parse_args(argv)

    rows, shown, listeners = load(args.db)
    print(f"wildcards shown: {shown:,} to {listeners} listener(s); with a verdict: {len(rows):,}")
    if not shown:
        print("nothing to read yet: no wildcard has been shown (settings.wildcard_rate, and a listener with")
        print("at least five signals in a queue that follows them rather than answers a request)")
        return 0
    s = summarize(rows, popularity_of({r[1] for r in rows}))
    print(f"kept {s['kept']:,}, not kept {s['not_kept']:,}, from {s['listeners']} listener(s)")
    if not s["readable"]:
        print(f"too few to read: a rate needs {MIN_VERDICTS} verdicts with at least {MIN_EACH} of each kind")
        return 0
    print("\n| ranking | AUC | 95% CI over listeners |\n|---|---|---|")
    for name in ("scorer", "popularity"):
        if name in s and s[name]["auc"] is not None:
            ci = s[name]["ci"]
            print(f"| {name} | {s[name]['auc']:.3f} | {f'{ci[0]:.3f}–{ci[1]:.3f}' if ci else 'one listener: none'} |")
    print("| chance | 0.500 | |")
    print("\n0.5 is a scorer that knows nothing about this listener beyond what put a song in its top")
    print("WILDCARD_DEPTH; the popularity row is the bar to clear.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
