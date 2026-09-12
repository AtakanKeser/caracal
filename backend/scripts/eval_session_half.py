"""Within one sitting, does the listener skip less at the end of it than at the start?

The cheapest honest test of "it gets to know you" that today's log can actually run. Every other
claim about learning needs weeks of history from many listeners; this one needs a single evening. If
the queue really tunes itself while somebody listens, the second half of a sitting should be skipped
less than the first — and if it does not, the log says so here rather than in a launch post.

A sitting is what `routers/profiles.py` already calls a visit: consecutive plays less than VISIT_GAP
(45 minutes) apart. The constant is imported, not copied, so the two can never drift.

Skips live in `feedback`, not in `plays` — the shipped `plays` table carries no outcome at all — so
each play is matched to the verdict on that same song within 20 minutes of its start. That reaches
6,268 of the 6,800 plays (92.2 %); the rest are counted as unjudged and left out of both halves.

**The pooled number is a trap on this data and the run prints both.** One sitting holds 4,912 of the
6,231 judged plays (78.8 %), so a pooled rate is that one listener's evening wearing everyone else's
name. The per-sitting paired delta, the sign test over sittings and a listener-level interval are
what this script actually reports.

No model is called and nothing is written: the log is opened read-only.

Usage: uv run --directory backend python scripts/eval_session_half.py [--min-judged 6]
"""

from __future__ import annotations

import argparse
import datetime as dt
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# One reader of the log and one definition of "resample listeners, not rows" for both replay
# scripts. scripts/ is on sys.path whenever either of them is run or imported.
from eval_next_item import History, bootstrap_ci, read_histories

from caracal.routers.profiles import VISIT_GAP

ROOT = Path(__file__).resolve().parents[2]

WINDOW = dt.timedelta(minutes=20)  # how long after a play its verdict may arrive
EARLY = dt.timedelta(seconds=60)  # a verdict may be stamped a moment before the play row it belongs to
MIN_JUDGED = 6  # judged plays before a sitting can be halved at all
SKIPS = ("skip",)
MIN_SESSIONS = 8  # below this the sign test cannot separate anything from coin flipping


def split_sessions(plays: list[tuple[dt.datetime, str]], gap: dt.timedelta = VISIT_GAP) -> list[list[tuple[dt.datetime, str]]]:
    """Consecutive plays into sittings. A silence longer than `gap` starts a new one.

    Strictly longer, to match the app: routers/profiles.py counts a new visit only when
    `now - last > VISIT_GAP`, so a silence of exactly the gap stays inside the sitting there.
    """
    if not plays:
        return []
    rows = sorted(plays, key=lambda r: r[0])
    out: list[list[tuple[dt.datetime, str]]] = [[rows[0]]]
    for prev, nxt in zip(rows, rows[1:], strict=False):
        if nxt[0] - prev[0] > gap:
            out.append([])
        out[-1].append(nxt)
    return out


def attach_verdicts(
    plays: list[tuple[dt.datetime, str]],
    feedback: list[tuple[dt.datetime, str, str, float | None, str | None]],
    window: dt.timedelta = WINDOW,
) -> list[str | None]:
    """What the listener did with each play: the nearest verdict on that same song, or None.

    Matching is by song and time because nothing joins the two tables: `feedback` carries no play id,
    and the shipped `plays` table carries no outcome. A verdict on a different song can never stand
    in for this one, and one that arrives after `window` belongs to a later hearing.
    """
    out: list[str | None] = []
    for at, track in plays:
        best: tuple[float, str] | None = None
        for when, tid, kind, _progress, _source in feedback:
            if tid != track:
                continue
            delta = (when - at).total_seconds()
            if -EARLY.total_seconds() <= delta <= window.total_seconds() and (best is None or abs(delta) < abs(best[0])):
                best = (delta, kind)
        out.append(None if best is None else best[1])
    return out


def halves(judged: list[str]) -> tuple[list[str], list[str]]:
    """Split a sitting down the middle. An odd play goes to the second half, so the first half is
    never the longer one — the claim under test is about the end of a sitting, and a shorter first
    half is the harder bar for it."""
    cut = len(judged) // 2
    return judged[:cut], judged[cut:]


def skip_rate(verdicts: list[str]) -> float:
    return sum(1 for k in verdicts if k in SKIPS) / len(verdicts) if verdicts else 0.0


def sign_test(down: int, up: int) -> float:
    """Two-sided exact binomial p at even odds. Sittings that moved not at all carry no sign and are
    left out, as a sign test must. No scipy in this project, and comb() is exact at these sizes."""
    n = down + up
    if n == 0:
        return 1.0
    k = min(down, up)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


@dataclass
class SessionStat:
    profile_id: str
    judged: int
    first: float
    second: float
    started: dt.datetime

    @property
    def delta(self) -> float:
        """Negative = the listener skipped less by the end of the sitting."""
        return self.second - self.first


def session_stats(histories: list[History], min_judged: int = MIN_JUDGED, gap: dt.timedelta = VISIT_GAP) -> list[SessionStat]:
    out: list[SessionStat] = []
    for hist in histories:
        for session in split_sessions(hist.plays, gap):
            judged = [k for k in attach_verdicts(session, hist.feedback) if k is not None]
            if len(judged) < min_judged:
                continue
            first, second = halves(judged)
            out.append(SessionStat(hist.profile_id, len(judged), skip_rate(first), skip_rate(second), session[0][0]))
    return out


def pooled(stats: list[SessionStat]) -> tuple[float, float, int, int]:
    """Skip rate over every judged play in each half, and how many plays that is."""
    f = sum(s.first * (s.judged // 2) for s in stats)
    s2 = sum(s.second * (s.judged - s.judged // 2) for s in stats)
    nf = sum(s.judged // 2 for s in stats)
    ns = sum(s.judged - s.judged // 2 for s in stats)
    return (f / nf if nf else 0.0, s2 / ns if ns else 0.0, nf, ns)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "caracal.sqlite3")
    ap.add_argument("--min-judged", type=int, default=MIN_JUDGED, help="judged plays before a sitting is halved")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    histories = read_histories(args.db)
    plays = sum(len(h.plays) for h in histories)
    sessions = [s for h in histories for s in split_sessions(h.plays)]
    judged_total = sum(
        1 for h in histories for s in split_sessions(h.plays) for k in attach_verdicts(s, h.feedback) if k is not None
    )
    print(f"{plays:,} plays from {len(histories)} listeners; a sitting breaks after {VISIT_GAP} of quiet")
    print(f"{len(sessions)} sittings; {judged_total:,} plays ({judged_total / plays:.1%}) have a verdict within {WINDOW}")

    stats = session_stats(histories, args.min_judged)
    if not stats:
        print(f"\nNOT ENOUGH DATA: no sitting reaches {args.min_judged} judged plays, so none can be halved.")
        return 0
    listeners = {s.profile_id for s in stats}
    biggest = max(stats, key=lambda s: s.judged)
    share = biggest.judged / sum(s.judged for s in stats)
    print(f"\n{len(stats)} sittings of at least {args.min_judged} judged plays, from {len(listeners)} listeners")
    print(
        f"largest single sitting: {biggest.judged:,} judged plays, {share:.1%} of them all"
        + ("  ← see below" if share > 0.5 else "")
    )

    print("\n| sitting | listener | judged | first half | second half | delta |")
    print("|---|---|---|---|---|---|")
    for i, s in enumerate(sorted(stats, key=lambda s: -s.judged), 1):
        print(f"| {i} | {s.profile_id[:8]} | {s.judged:,} | {s.first:.3f} | {s.second:.3f} | {s.delta:+.3f} |")

    pf, ps, nf, ns = pooled(stats)
    rest = [s for s in stats if s is not biggest]
    rf, rs, rnf, rns = pooled(rest)
    print("\n| how the halves are counted | first half | second half | change |")
    print("|---|---|---|---|")
    print(f"| pooled over every judged play ({nf:,} / {ns:,}) | {pf:.3f} | {ps:.3f} | {ps - pf:+.3f} |")
    print(f"| pooled without the largest sitting ({rnf:,} / {rns:,}) | {rf:.3f} | {rs:.3f} | {rs - rf:+.3f} |")
    deltas = np.array([s.delta for s in stats])
    print(
        f"| every sitting counted once (n={len(stats)}) | {np.mean([s.first for s in stats]):.3f} "
        f"| {np.mean([s.second for s in stats]):.3f} | {deltas.mean():+.3f} |"
    )

    down = int((deltas < 0).sum())
    up = int((deltas > 0).sum())
    flat = len(deltas) - down - up
    lo, hi = bootstrap_ci(deltas, np.array([s.profile_id for s in stats]), np.random.default_rng(args.seed))
    band = "–" if np.isnan(lo) else f"{lo:+.3f}…{hi:+.3f}"
    print(f"\nsittings where the second half was skipped less: {down}; more: {up}; identical: {flat}")
    print(f"sign test over the {down + up} sittings that moved: p = {sign_test(down, up):.3f}")
    print(f"mean delta {deltas.mean():+.4f}, median {np.median(deltas):+.4f}, 95% CI over listeners {band}")

    print("\nPer listener\n\n| listener | sittings | judged | mean delta |\n|---|---|---|---|")
    by: dict[str, list[SessionStat]] = defaultdict(list)
    for s in stats:
        by[s.profile_id].append(s)
    for pid, v in sorted(by.items(), key=lambda kv: -sum(s.judged for s in kv[1])):
        print(f"| {pid[:8]} | {len(v)} | {sum(s.judged for s in v):,} | {np.mean([s.delta for s in v]):+.3f} |")

    print("\nVerdict")
    if len(stats) < MIN_SESSIONS or len(listeners) < 5:
        print(f"  NOT ENOUGH DATA: {len(stats)} sittings from {len(listeners)} listeners cannot separate this from chance.")
    elif np.isnan(lo) or lo <= 0 <= hi:
        print("  No effect the log can show. The interval straddles zero, so this data supports no claim that")
        print("  a listener is skipping less by the end of a sitting — in either direction.")
    elif hi < 0:
        print("  Second halves really are skipped less across sittings, and the interval clears zero.")
    else:
        print("  Second halves are skipped MORE across sittings, and the interval clears zero.")
    if share > 0.5:
        print(f"  Quote the per-sitting rows, never the pooled one: {share:.1%} of the judged plays are one sitting,")
        print("  so the pooled line is a single listener's evening reported as if it were everyone's.")
    kinds = Counter(
        k for h in histories for s in split_sessions(h.plays) for k in attach_verdicts(s, h.feedback) if k is not None
    )
    print(f"  verdicts behind all of this: {dict(kinds.most_common())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
