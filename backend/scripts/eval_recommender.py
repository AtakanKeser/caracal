"""Measure whether the recommender really learns from likes, dislikes and skips.

Every scenario drives the public HTTP API of a running backend the way the web client
does. Each learner profile is paired with a control profile that gets the same onboarding
and no feedback at all, so drift and the random term in the scorer (W_RAND) can be told
apart from real learning. Tracks that received feedback are excluded from the measurement
queues, so a rising share means *new* recommendations moved, not the taught tracks coming
back.

Usage: uv run --directory backend python scripts/eval_recommender.py [http://localhost:8010]
"""

from __future__ import annotations

import statistics
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from typing import Any

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8010"
SAMPLE = 48  # tracks per measurement
QUEUE = 8  # queue size per request, as the web client asks for it
ONBOARDING = ["rock", "pop", "electronic", "metal", "hip hop", "jazz"]

Item = dict[str, Any]  # {"track": {...}, "reason": str, "explore": bool}
Rule = Callable[[dict[str, Any]], tuple[str, float | None] | None]


class Api:
    def __init__(self, base: str) -> None:
        self.c = httpx.Client(base_url=base, timeout=120.0)

    def profile(self, name: str, families: Iterable[str], moods: Iterable[str] = ()) -> str:
        pid = self.c.post("/profiles", json={"name": name}).json()["id"]
        body = {"families": list(families), "decades": [], "moods": list(moods), "seed_track_ids": []}
        self.c.put(f"/profiles/{pid}/onboarding", json=body).raise_for_status()
        return pid

    def queue(self, pid: str, size: int = QUEUE, exclude: Iterable[str] = ()) -> dict[str, Any]:
        r = self.c.post(f"/profiles/{pid}/queue", json={"size": size, "exclude_ids": list(exclude)})
        r.raise_for_status()
        return r.json()

    def feedback(self, pid: str, track_id: str, kind: str, progress: float | None = None) -> None:
        body: dict[str, Any] = {"track_id": track_id, "kind": kind, "source": "preview"}
        if progress is not None:
            body["progress"] = progress
        self.c.post(f"/profiles/{pid}/feedback", json=body).raise_for_status()


def sample(api: Api, pid: str, exclude: Iterable[str] = (), n: int = SAMPLE) -> tuple[list[Item], dict[str, Any]]:
    """Collect `n` distinct recommendations by paging through fresh queues."""
    seen = set(exclude)
    items: list[Item] = []
    last: dict[str, Any] = {}
    while len(items) < n:
        last = api.queue(pid, QUEUE, seen)
        batch = last["items"]
        if not batch:
            break
        for it in batch:
            items.append(it)
            seen.add(it["track"]["id"])
    return items[:n], last


def teach(api: Api, pid: str, rounds: int, rule: Rule) -> dict[str, str]:
    """Play out `rounds` queues, reacting to each track with `rule`. Returns track id -> kind."""
    taught: dict[str, str] = {}
    for _ in range(rounds):
        q = api.queue(pid, QUEUE, taught.keys())
        if not q["items"]:
            break
        for it in q["items"]:
            track = it["track"]
            verdict = rule(track)
            if verdict is None:
                continue
            kind, progress = verdict
            api.feedback(pid, track["id"], kind, progress)
            taught[track["id"]] = kind
    return taught


def share(items: list[Item], family: str) -> float:
    if not items:
        return 0.0
    return sum(family in it["track"]["families"] for it in items) / len(items)


def feature(items: list[Item], key: str) -> float:
    return statistics.fmean(it["track"]["features"][key] for it in items) if items else 0.0


def explores(items: list[Item]) -> int:
    return sum(1 for it in items if it.get("explore"))


def pct(x: float) -> str:
    return f"{x * 100:5.1f}%"


def line(label: str, before: float, after: float) -> str:
    return f"  {label:<26} {pct(before)} -> {pct(after)}  {(after - before) * 100:+6.1f}pp"


def counts(taught: dict[str, str]) -> str:
    return ", ".join(f"{k}={v}" for k, v in sorted(Counter(taught.values()).items()))


def rule_like_dislike(liked: str, disliked: str) -> Rule:
    def rule(track: dict[str, Any]) -> tuple[str, float | None] | None:
        fams = track["families"]
        if liked in fams:
            return ("like", None)
        if disliked in fams:
            return ("dislike", None)
        return ("skip", 0.15)

    return rule


def scenario_learning(api: Api) -> tuple[str, dict[str, str], float]:
    """Like one family, dislike another; a control profile receives no feedback."""
    liked, disliked = "metal", "hip hop"
    print(f"\n1. LEARNING  like '{liked}', dislike '{disliked}', skip the rest at 15%")
    learner = api.profile("eval-learner", ONBOARDING)
    control = api.profile("eval-control", ONBOARDING)

    before_l, q0 = sample(api, learner)
    before_c, _ = sample(api, control)
    print(f"   before: cold_start={q0['cold_start']}  label={q0['label']!r}  pool={q0['pool_size']:,}")

    taught = teach(api, learner, rounds=6, rule=rule_like_dislike(liked, disliked))
    print(f"   taught {len(taught)} tracks: {counts(taught)}")

    after_l, q1 = sample(api, learner, exclude=taught.keys())
    after_c, _ = sample(api, control)
    print(f"   after:  cold_start={q1['cold_start']}  label={q1['label']!r}  discovery slots={explores(after_l)}")

    print("  learner")
    print(line(f"{liked} share", share(before_l, liked), share(after_l, liked)))
    print(line(f"{disliked} share", share(before_l, disliked), share(after_l, disliked)))
    print(line("mean energy", feature(before_l, "energy"), feature(after_l, "energy")))
    print(line("mean valence", feature(before_l, "valence"), feature(after_l, "valence")))
    print("  control (no feedback)")
    print(line(f"{liked} share", share(before_c, liked), share(after_c, liked)))
    print(line(f"{disliked} share", share(before_c, disliked), share(after_c, disliked)))
    print(line("mean energy", feature(before_c, "energy"), feature(after_c, "energy")))
    return learner, taught, share(after_l, liked)


def scenario_reversal(api: Api, learner: str, taught: dict[str, str], metal_after: float) -> None:
    """Change your mind: the same profile now dislikes what it used to like."""
    print("\n2. REVERSAL  the same profile now dislikes 'metal' and likes 'jazz'")
    before, _ = sample(api, learner, exclude=taught.keys())
    flipped = teach(api, learner, rounds=6, rule=rule_like_dislike("jazz", "metal"))
    print(f"   taught {len(flipped)} more tracks: {counts(flipped)}")
    after, _ = sample(api, learner, exclude=set(taught) | set(flipped))
    print(line("metal share", metal_after, share(after, "metal")))
    print(line("jazz share", share(before, "jazz"), share(after, "jazz")))


def scenario_negative_strength(api: Api, repeats: int = 3) -> None:
    """How hard does each negative signal push? dislike vs early skip vs late skip.

    A single run cannot separate these: with 48 sampled tracks the sampling noise on a ~20%
    share is close to 6pp, so each variant is repeated on fresh profiles and averaged.
    """
    target = "electronic"
    print(f"\n3. NEGATIVE SIGNALS  push back on '{target}', mean of {repeats} runs on fresh profiles")

    def punish(kind: str, progress: float | None) -> Rule:
        def rule(track: dict[str, Any]) -> tuple[str, float | None] | None:
            if target in track["families"]:
                return (kind, progress)
            return ("complete", None)

        return rule

    variants = [("dislike", "dislike", None), ("skip at 10%", "skip", 0.10), ("skip at 90%", "skip", 0.90)]
    for label, kind, progress in variants:
        deltas: list[float] = []
        for run in range(repeats):
            pid = api.profile(f"eval-neg-{label}-{run}", ONBOARDING)
            before, _ = sample(api, pid)
            taught = teach(api, pid, rounds=5, rule=punish(kind, progress))
            after, _ = sample(api, pid, exclude=taught.keys())
            deltas.append(share(after, target) - share(before, target))
        mean = statistics.fmean(deltas) * 100
        spread = " ".join(f"{d * 100:+.1f}" for d in deltas)
        print(f"  {label:<26} mean {mean:+6.1f}pp   runs: {spread}")


def scenario_cold_start(api: Api) -> None:
    """The cold-start flag should clear and a discovery slot should appear once signals arrive."""
    print("\n4. COLD START  flag and discovery slot as feedback accumulates")
    pid = api.profile("eval-cold", ONBOARDING)
    q = api.queue(pid)
    print(f"   0 signals: cold_start={q['cold_start']}  label={q['label']!r}  discovery slots={explores(q['items'])}")
    for it in q["items"][:6]:
        api.feedback(pid, it["track"]["id"], "like")
    q = api.queue(pid)
    print(f"   6 signals: cold_start={q['cold_start']}  label={q['label']!r}  discovery slots={explores(q['items'])}")
    print("   sample reasons: " + " | ".join(it["reason"] for it in q["items"][:3]))


def main() -> int:
    api = Api(BASE)
    health = api.c.get("/health").json()
    print(f"backend {BASE}  catalog={health['catalog_size']:,}  sample={SAMPLE} tracks per measurement")
    learner, taught, metal_after = scenario_learning(api)
    scenario_reversal(api, learner, taught, metal_after)
    scenario_negative_strength(api)
    scenario_cold_start(api)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
