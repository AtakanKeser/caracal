"""Does the scorer put the song a listener actually played next near the top?

The suite measures whether a request is understood (eval_chat), whether the first five songs suit
(eval_judge) and whether a space groups genres by family (eval_spaces). None of them measures the
sentence the product is sold on — that the DJ comes to know a listener and keeps being right. This
one replays the log: for every play, the listener is rebuilt from *only* what had happened before
that moment, the real scorer ranks the whole catalog, and the song they actually started next is the
answer sheet.

Three columns, so a number means something on its own: chance (a random score per row), global
popularity (the catalog's own column, which is most of what a cold listener gets today) and today's
`score_all`, called the way production calls it — the same profile builder, the same clip space,
the same weights.

**Read the honesty block the run prints before quoting any of this.** The data is thin. 40 listeners
have ever played anything, over 6,800 plays, and 75.7 % of those plays belong to a single profile.
4,168 of them (61.3 %) are a song that profile had already played: any taste term ranks those high
for reasons that have nothing to do with knowing a listener, so repeats and first-time songs are
always reported apart, and the first-time column is the one that answers the question.

**And the loop is closed.** 6,257 of the 6,275 plays logged since the impression log opened (99.7 %)
were of a song this very recommender had already put in front of that listener; for first-ever plays
it is 2,129 of 2,147 (99.2 %). A listener can only play what was queued, and what was queued is what
`score_all` ranked highest, so a high score here is mostly the scorer agreeing with itself. Every
step carries whether it had been shown, and the run reports the never-shown ones on their own — that
subset is the only part of this log that asks an open question, and today it is far too small to
answer one. The impression log itself only opened on 2026-09-09 14:29, a day after the first plays,
so steps older than that cannot be checked either way and are set aside rather than counted as never
shown. Until a slot shows something the scorer did not choose, treat the headline as a regression
guard, not as evidence the DJ has learned anybody.

Candidates are the whole catalog, not the queue's pool: `build_queue` drops the recently played and
the disliked, and this measures the scorer, not the exclusion list. The sampled pool is drawn by
default from the 282,864 rows with a measured popularity, because that is where recommendations
actually come from; drawing it from all 2,192,339 rows (`--pool-from catalog`) fills the field with
the unmeasured long tail and flatters every column that knows anything at all.

Nothing here calls a model. The log is opened read-only and the scratch history lives in memory.

Usage: uv run --directory backend python scripts/eval_next_item.py [--max-per-profile 120] [--pool 1000]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import contextlib
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from caracal import db as db_mod
from caracal.audio import get_audio_space
from caracal.catalog import Catalog, get_catalog
from caracal.recommender import build_profile, score_all

ROOT = Path(__file__).resolve().parents[2]

WARMUP = 3  # plays a listener must already have before the first prediction is asked of the scorer
COLUMNS = ("chance", "popularity", "score_all")
TOP_K = 10  # recall@10, as asked; also reported at 100 over the full catalog
MIN_PROFILES = 5  # below this the per-profile bootstrap has nothing to resample
MIN_STEPS = 50


# --------------------------------------------------------------------------- the log


@dataclass
class History:
    """One listener's whole log, in time order. Plain tuples so a test can build one by hand."""

    profile_id: str
    name: str = "Listener"
    locale: str | None = None
    onboarding: dict | None = None
    # (at, track_id, kind, progress, source)
    feedback: list[tuple[dt.datetime, str, str, float | None, str | None]] = field(default_factory=list)
    plays: list[tuple[dt.datetime, str]] = field(default_factory=list)
    # every song the recommender has put in front of this listener, and when: 99.7 % of plays are in
    # here, which is the single most important thing to know about any number this script prints
    impressions: list[tuple[dt.datetime, str]] = field(default_factory=list)


def read_histories(db: Path) -> list[History]:
    """Every profile that has ever played something, read-only.

    Only the columns the shipped database actually has: its `plays` table predates the ORM's
    listened_ms / duration_ms / source, and selecting the whole entity would fail on the real file.
    """
    out: list[History] = []
    with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
        rows = con.execute(
            "SELECT id, name, locale, onboarding FROM profiles WHERE id IN (SELECT DISTINCT profile_id FROM plays)"
        ).fetchall()
        for pid, name, locale, onboarding in rows:
            hist = History(pid, name or "Listener", locale, json.loads(onboarding) if onboarding else None)
            for at, tid, kind, progress, source in con.execute(
                "SELECT created_at, track_id, kind, progress, source FROM feedback WHERE profile_id = ? ORDER BY created_at",
                (pid,),
            ):
                hist.feedback.append((dt.datetime.fromisoformat(at), tid, kind, progress, source))
            for at, tid in con.execute("SELECT started_at, track_id FROM plays WHERE profile_id = ? ORDER BY started_at", (pid,)):
                hist.plays.append((dt.datetime.fromisoformat(at), tid))
            for at, tid in con.execute(
                "SELECT created_at, track_id FROM recommendations WHERE profile_id = ? ORDER BY created_at", (pid,)
            ):
                hist.impressions.append((dt.datetime.fromisoformat(at), tid))
            hist.feedback.sort(key=lambda r: r[0])
            hist.plays.sort(key=lambda r: r[0])
            hist.impressions.sort(key=lambda r: r[0])
            out.append(hist)
    return out


# --------------------------------------------------------------------------- ranking


def midrank(scores: np.ndarray, row: int) -> float:
    """Where the target sits, counting a block of ties as its middle place.

    1,913,184 catalog rows (87.3 %) share popularity exactly 0, so the popularity column is one
    enormous tie. First-past-the-post ranking would hand that column either rank 1 or rank ~1.9 M on
    the very same data, depending on how numpy happened to sort; the midrank is the average place
    over the tied block, which is what the column has actually earned.
    """
    v = scores[row]
    greater = int((scores > v).sum())
    ties = int((scores == v).sum())  # counts the target itself
    return greater + (ties + 1) / 2


def evenly_spaced(lo: int, hi: int, k: int) -> list[int]:
    """At most k indices from range(lo, hi), spread across it.

    One profile holds 5,145 of the 6,800 plays; taking its first k steps would measure that
    listener's first evening and call it the system. Spreading them covers the whole history.
    """
    n = hi - lo
    if n <= 0:
        return []
    if k >= n:
        return list(range(lo, hi))
    return [lo + int(round(i * (n - 1) / (k - 1))) for i in range(k)] if k > 1 else [lo]


def before(events: list, cutoff: dt.datetime) -> list:
    """The events that had already happened, strictly before the moment being predicted.

    Strict, and on the event's own timestamp: the verdict on a song usually lands *after* the next
    song has started, and letting one of those in would be telling the scorer the answer.
    """
    return [e for e in events if e[0] < cutoff]


@dataclass
class Step:
    profile_id: str
    row: int  # catalog row of the song actually played next
    repeat: bool  # this profile had already played it before this moment
    region: str
    decade: int  # 0 = the catalog has no year for it
    shown: bool = False  # the recommender had already queued this song to this listener
    at: dt.datetime | None = None  # when it was played, to tell "never shown" from "before the log existed"
    full: dict[str, float] = field(default_factory=dict)  # column -> rank over the whole catalog
    pool: dict[str, float] = field(default_factory=dict)  # column -> rank inside the sampled pool


def replay(
    catalog: Catalog,
    hist: History,
    *,
    warmup: int = WARMUP,
    max_steps: int = 120,
    pool: int = 1000,
    candidates: np.ndarray | None = None,
    seed: int = 0,
) -> list[Step]:
    """Predict every play after the warmup from the events that preceded it.

    The prefix is grown in place instead of rebuilt: the scratch database only ever gains rows, so
    the whole history costs one pass rather than one database per prediction.
    """
    engine = create_engine("sqlite://")  # in memory: the real log is never written to
    db_mod.Base.metadata.create_all(engine)
    steps: list[Step] = []
    with sessionmaker(engine)() as session:
        profile = db_mod.Profile(id=hist.profile_id, name=hist.name, locale=hist.locale, onboarding=hist.onboarding)
        session.add(profile)
        session.commit()
        wanted = set(evenly_spaced(warmup, len(hist.plays), max_steps))
        fed = pl = im = 0  # how much of each log has been copied into the scratch database so far
        played: set[str] = {tid for _, tid in hist.plays[:warmup]}
        shown: set[str] = set()
        for t in range(warmup, len(hist.plays)):
            at, target = hist.plays[t]
            if t in wanted and (row := catalog.id_to_idx.get(target)) is not None:
                while fed < len(hist.feedback) and hist.feedback[fed][0] < at:
                    when, tid, kind, progress, source = hist.feedback[fed]
                    session.add(
                        db_mod.Feedback(
                            profile_id=hist.profile_id, track_id=tid, kind=kind, progress=progress, source=source, created_at=when
                        )
                    )
                    fed += 1
                while pl < t and hist.plays[pl][0] < at:
                    session.add(db_mod.Play(profile_id=hist.profile_id, track_id=hist.plays[pl][1], started_at=hist.plays[pl][0]))
                    pl += 1
                while im < len(hist.impressions) and hist.impressions[im][0] < at:
                    shown.add(hist.impressions[im][1])
                    im += 1
                session.commit()
                tp = build_profile(catalog, session, profile)
                steps.append(
                    _one(catalog, tp, row, hist.profile_id, target in played, target in shown, pool, candidates, seed + t, at)
                )
            played.add(target)
    engine.dispose()
    return steps


def _one(
    catalog: Catalog,
    tp,
    row: int,
    profile_id: str,
    repeat: bool,
    shown: bool,
    pool: int,
    candidates: np.ndarray | None,
    seed: int,
    at: dt.datetime | None = None,
) -> Step:
    """Rank the target under each column, over the whole catalog and inside one shared sample."""
    rng = np.random.default_rng(seed)
    scores = {
        "chance": rng.random(catalog.size, dtype="float32"),
        "popularity": catalog.popularity,
        # the production scorer, untouched; its own random term gets its own generator so the
        # chance column above cannot shift it
        "score_all": score_all(catalog, tp, np.random.default_rng(seed)),
    }
    # recall@10 over 2.19 M rows is ~0 for every column and would hide every difference, so the same
    # metric is also taken inside a pool of at most `pool` songs, drawn once and shared by all three
    # columns so the comparison is paired. The draw is with replacement and then made a set, which
    # costs about 0.2 % of the slots at 999 draws from the 282,864-row default field.
    n = catalog.size if candidates is None else len(candidates)
    draw = rng.integers(0, n, size=max(pool - 1, 0))
    sample = np.unique(np.append(draw if candidates is None else candidates[draw], row))
    here = int(np.searchsorted(sample, row))
    year = int(catalog.year[row])
    region = str(catalog.region[row]) or "(none)"
    step = Step(profile_id, row, repeat, region, (year // 10) * 10 if year > 0 else 0, shown, at)
    for name, s in scores.items():
        step.full[name] = midrank(s, row)
        step.pool[name] = midrank(s[sample], here)
    return step


# --------------------------------------------------------------------------- reporting


def summarise(steps: list[Step], column: str) -> dict[str, float]:
    if not steps:
        return {}
    full = np.array([s.full[column] for s in steps])
    pool = np.array([s.pool[column] for s in steps])
    return {
        "recall@10 in pool": float((pool <= TOP_K).mean()),
        "recall@100": float((full <= 100).mean()),
        "MRR": float((1.0 / full).mean()),
        "median percentile": float(np.median(full)),
    }


def bootstrap_ci(values: np.ndarray, groups: np.ndarray, rng: np.random.Generator, rounds: int = 1000) -> tuple[float, float]:
    """95 % interval from resampling whole listeners, never single predictions.

    75.7 % of the plays belong to one profile and a listener's steps are anything but independent of
    each other, so resampling steps would report an interval several times narrower than the truth.
    """
    ids = np.unique(groups)
    if len(ids) < 2 or not len(values):
        return (float("nan"), float("nan"))
    idx = [np.flatnonzero(groups == g) for g in ids]
    means = np.empty(rounds)
    for b in range(rounds):
        pick = rng.integers(0, len(ids), size=len(ids))
        means[b] = values[np.concatenate([idx[p] for p in pick])].mean()
    return (float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5)))


def hits(steps: list[Step], column: str) -> np.ndarray:
    return np.array([float(s.pool[column] <= TOP_K) for s in steps])


def table(title: str, steps: list[Step], rng: np.random.Generator) -> None:
    print(f"\n{title} (n={len(steps):,}, {len({s.profile_id for s in steps})} listeners)")
    if not steps:
        print("  nothing to measure")
        return
    groups = np.array([s.profile_id for s in steps])
    print("\n| column | recall@10 in pool | 95% CI | recall@100 of the catalog | MRR | median rank |")
    print("|---|---|---|---|---|---|")
    for c in COLUMNS:
        m = summarise(steps, c)
        lo, hi = bootstrap_ci(hits(steps, c), groups, rng)
        ci = "–" if np.isnan(lo) else f"{lo:.3f}–{hi:.3f}"
        cells = f"{m['recall@10 in pool']:.3f} | {ci} | {m['recall@100']:.4f} | {m['MRR']:.5f} | {m['median percentile']:,.0f}"
        print(f"| {c} | {cells} |")
    # the only question the owner is asking: is the scorer better than ranking by popularity? Paired,
    # on the same predictions, so the sampling of the steps themselves cancels out.
    delta = hits(steps, "score_all") - hits(steps, "popularity")
    lo, hi = bootstrap_ci(delta, groups, rng)
    band = "–" if np.isnan(lo) else f"{lo:+.3f}…{hi:+.3f}"
    verdict = "no" if np.isnan(lo) or lo <= 0 <= hi else "yes"
    print(f"\n  score_all − popularity, recall@10: {delta.mean():+.3f} (95% CI {band}) → separated from zero: {verdict}")


def breakdown(steps: list[Step], key, label: str, floor: int = 20) -> None:
    by: dict[object, list[Step]] = defaultdict(list)
    for s in steps:
        by[key(s)].append(s)
    shown = [(k, v) for k, v in by.items() if len(v) >= floor]
    print(f"\n{label} (groups with at least {floor} predictions; {len(by) - len(shown)} smaller ones left out)")
    if not shown:
        print("  no group is big enough to report")
        return
    print("\n| group | n | listeners | chance | popularity | score_all |")
    print("|---|---|---|---|---|---|")
    for k, v in sorted(shown, key=lambda kv: -len(kv[1])):
        cells = " | ".join(f"{summarise(v, c)['recall@10 in pool']:.3f}" for c in COLUMNS)
        print(f"| {k} | {len(v):,} | {len({s.profile_id for s in v})} | {cells} |")


def enough_data(steps: int, profiles: int) -> tuple[bool, str]:
    """Say plainly when the log cannot answer the question, instead of printing a number anyway."""
    if profiles < MIN_PROFILES:
        return False, f"{profiles} listeners is too few to resample; no interval here means anything"
    if steps < MIN_STEPS:
        return False, f"{steps} predictions is too few for a rate to be worth reading"
    return True, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "caracal.sqlite3")
    ap.add_argument("--max-per-profile", type=int, default=120, help="predictions per listener, spread over their history")
    ap.add_argument("--pool", type=int, default=1000, help="candidates in the sampled pool recall@10 is taken over")
    ap.add_argument(
        "--pool-from",
        choices=("known", "catalog"),
        default="known",
        help="draw the pool from the rows with a measured popularity (default) or from every row",
    )
    ap.add_argument("--warmup", type=int, default=WARMUP, help="plays before the first prediction")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    catalog = get_catalog()
    # The clip space is a global the scorer reads through current_space(); loading it once from the
    # real log keeps W_HEARD alive for every prediction. Without this the replay would be scoring
    # with a term production has and the eval does not, and would understate the scorer.
    engine = create_engine(f"sqlite:///file:{args.db}?mode=ro&uri=true")
    with sessionmaker(engine)() as session:
        space = get_audio_space(session, catalog)
    engine.dispose()

    histories = read_histories(args.db)
    plays = sum(len(h.plays) for h in histories)
    heard = 0 if space is None else len(space.rows)
    print(f"catalog {catalog.size:,} rows; clip space {heard:,} songs listened to")
    print(f"{len(histories)} listeners have ever played something, {plays:,} plays between them")

    # Recommendations come from the rows whose popularity somebody measured, so a pool of random
    # catalog rows would be 87.3 % songs the queue could never have offered: an easy field flatters
    # every column that knows anything. `--pool-from catalog` restores the easy version.
    candidates = None if args.pool_from == "catalog" else np.flatnonzero(catalog.pop_known)
    field = catalog.size if candidates is None else len(candidates)
    print(f"pool drawn from {field:,} rows ({args.pool_from})")

    rng = np.random.default_rng(args.seed)
    steps: list[Step] = []
    for hist in sorted(histories, key=lambda h: -len(h.plays)):
        steps.extend(
            replay(
                catalog,
                hist,
                warmup=args.warmup,
                max_steps=args.max_per_profile,
                pool=args.pool,
                candidates=candidates,
                seed=args.seed,
            )
        )
    if not steps:
        print("\nno listener has enough plays to predict anything")
        return 1

    per_profile = defaultdict(int)
    for s in steps:
        per_profile[s.profile_id] += 1
    top = max(per_profile.values()) / len(steps)
    print(
        f"\n{len(steps):,} predictions from {len(per_profile)} listeners "
        f"(warmup {args.warmup}, at most {args.max_per_profile} each, spread over their history)"
    )
    ok, why = enough_data(len(steps), len(per_profile))
    print(f"largest listener's share of the predictions: {top:.1%}" + ("  ← one listener dominates" if top > 0.5 else ""))
    if not ok:
        print(f"\nNOT ENOUGH DATA: {why}. Everything below is printed for the record, not to be quoted.")

    news = [s for s in steps if not s.repeat]
    reps = [s for s in steps if s.repeat]
    print(f"\n{len(reps):,} of the {len(steps):,} predictions ({len(reps) / len(steps):.1%}) are a song this listener had")
    print("already played. A taste vector ranks those high for reasons that are not discovery, so the")
    print("first-time tables below are the ones that answer the question.")

    # The impression log opened a day after the first plays. A step from before it has no impressions
    # to be found in, so calling it "never shown" would be reading a missing table as evidence.
    log_start = min((h.impressions[0][0] for h in histories if h.impressions), default=None)

    def before_log(s: Step) -> bool:
        return log_start is not None and s.at is not None and s.at < log_start

    seen = [s for s in news if s.shown]
    early = [s for s in news if not s.shown and before_log(s)]
    unseen = [s for s in news if not s.shown and not before_log(s)]
    print(f"\nCLOSED LOOP: {len(seen):,} of those {len(news):,} first-time predictions ({len(seen) / max(len(news), 1):.1%})")
    print("are a song this same recommender had already queued to this listener. They could not have")
    print("played anything else, so on those steps the scorer is mostly agreeing with itself.")
    if early:
        when = log_start.strftime("%Y-%m-%d %H:%M") if log_start else "?"
        print(f"A further {len(early):,} were played before the impression log opened on {when}, so whether")
        print("they were ever shown is unknowable; they are left out of the never-shown table, not counted as new.")

    table("FIRST-TIME SONGS — every one, closed loop included", news, rng)
    table("FIRST-TIME AND NEVER SHOWN — the only open question in this log", unseen, rng)
    table("REPEATS — how well the scorer remembers", reps, rng)
    table("EVERYTHING TOGETHER", steps, rng)

    breakdown(news, lambda s: s.region, "First-time songs by region / language of the answer")
    breakdown(news, lambda s: s.decade or "unknown", "First-time songs by decade of the answer")

    print("\nPer listener (first-time songs only)\n")
    print("| listener | predictions | plays in log | chance | popularity | score_all |")
    print("|---|---|---|---|---|---|")
    by_p: dict[str, list[Step]] = defaultdict(list)
    for s in news:
        by_p[s.profile_id].append(s)
    total = {h.profile_id: len(h.plays) for h in histories}
    for pid, v in sorted(by_p.items(), key=lambda kv: -len(kv[1])):
        cells = " | ".join(f"{summarise(v, c)['recall@10 in pool']:.3f}" for c in COLUMNS)
        print(f"| {pid[:8]} | {len(v):,} | {total.get(pid, 0):,} | {cells} |")

    print("\nHow to read this")
    print(f"  recall@10 in pool: the answer beat all but 9 of at most {args.pool} songs from the {args.pool_from} field.")
    print(f"  Chance is about {TOP_K / args.pool:.3f} by construction; a column at chance has learned nothing.")
    print(f"  recall@100 and MRR are over all {catalog.size:,} rows, where being right at all is rare.")
    print("  The CI resamples listeners, not predictions, because one listener owns most of them.")
    print("  A high score on the closed-loop rows means the scorer ranks its own queue highly, which")
    print("  is worth having as a regression guard and is not evidence that it has learned a listener.")
    print("  The never-shown table is the one that could be; it needs a slot that shows what the")
    print("  scorer did not pick before it will ever have enough rows to read.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
