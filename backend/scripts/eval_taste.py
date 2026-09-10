"""Does the space taken from the clips make the scorer's picks better?

A held-out-neighbourhood test through the real scorer. Each round invents a listener who liked
five songs from one genre family, then asks the scorer to pick ten out of a pool holding fifteen
more songs from that family and a hundred and fifty from other families. Sharing a family is the
only label the catalog has, so it stands in for "the listener would want this".

The family term is left switched off on purpose: it already knows the answer, and this question is
about the two audio spaces, not about the genre column. Everything else in the scorer runs as it
does in production.

Only songs that have been listened to take part, on both sides. While the pass is still running,
that keeps the comparison about the space and not about which half of the catalog it covers yet.

Usage: uv run --group ml --directory backend python scripts/eval_taste.py [--rounds 40]
"""

from __future__ import annotations

import argparse
from collections import defaultdict

import numpy as np

from caracal import recommender
from caracal.audio import AudioSpace, get_audio_space
from caracal.catalog import get_catalog
from caracal.db import get_session
from caracal.recommender import TasteProfile, score_all

TAUGHT = 5  # songs the listener liked
HOLDOUT = 15  # songs from the same family they never saw
DISTRACTORS = 150  # songs from other families
TOP_K = 10


def profile(catalog, space: AudioSpace | None, taught: np.ndarray, use_audio: bool) -> TasteProfile:
    """A listener who liked exactly these songs. The nine-feature vector is always set, even for
    the clips-only column: leaving it out would make the profile *cold*, and a cold profile takes a
    different path through the scorer (twice the popularity, a penalty on obscure songs). That
    column is switched off with its weight instead, so every column is the same scorer."""
    tp = TasteProfile(allow_all_regions=True)
    w = np.ones(len(taught), dtype="float32")
    tp.positive = catalog.vector_from_tracks(taught, w)
    if use_audio and space is not None:
        tp.heard_positive = space.vector_from(taught, w)
    return tp


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=40, help="listeners invented per family")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--weights", default="0.5,1,2,3,5", help="values of W_HEARD to try")
    args = ap.parse_args()

    catalog = get_catalog()
    space = get_audio_space(next(get_session()), catalog)
    if space is None:
        print("nothing has been listened to yet")
        return 1

    heard = space.rows
    print(f"{len(heard):,} songs listened to, out of {catalog.size:,}")

    # family -> the listened-to rows in it, and each row's artist, so a listener never learns and is
    # then tested on the same act.
    by_family: dict[str, list[int]] = defaultdict(list)
    for i in heard:
        for f in catalog.families_at(int(i)):
            by_family[f].append(int(i))
    families = sorted(f for f, rows in by_family.items() if len(rows) >= TAUGHT + HOLDOUT + 10)
    if not families:
        print("no family has enough listened-to songs yet")
        return 1

    rng = np.random.default_rng(args.seed)
    weights = [float(w) for w in args.weights.split(",")]
    # name -> (use clips, use nine features, weight on the clips term)
    variants: dict[str, tuple[bool, bool, float]] = {"nine features": (False, True, 0.0)}
    for w in weights:
        variants[f"clips x{w:g}"] = (True, False, w)
        variants[f"both x{w:g}"] = (True, True, w)
    hits: dict[str, list[float]] = {k: [] for k in variants}
    per_family: dict[str, dict[str, list[float]]] = defaultdict(lambda: {k: [] for k in variants})

    for fam in families:
        inside = np.asarray(by_family[fam], dtype="int64")
        outside = np.asarray([i for i in heard if fam not in catalog.families_at(int(i))], dtype="int64")
        if len(outside) < DISTRACTORS:
            continue
        for _ in range(args.rounds):
            picked = pick_distinct_artists(catalog, inside, TAUGHT + HOLDOUT, rng)
            if picked is None:
                continue
            taught, holdout = picked[:TAUGHT], picked[TAUGHT:]
            distractors = rng.choice(outside, size=DISTRACTORS, replace=False)
            pool = np.concatenate([holdout, distractors])
            wanted = set(int(i) for i in holdout)
            for name, (use_audio, use_features, weight) in variants.items():
                tp = profile(catalog, space, taught, use_audio)
                recommender.W_HEARD = weight
                recommender.W_SIM = 1.0 if use_features else 0.0
                scores = score_all(catalog, tp, np.random.default_rng(0))[pool]
                top = pool[np.argsort(-scores)[:TOP_K]]
                share = sum(1 for i in top if int(i) in wanted) / TOP_K
                hits[name].append(share)
                per_family[fam][name].append(share)

    recommender.W_SIM = 1.0
    chance = HOLDOUT / (HOLDOUT + DISTRACTORS)
    rounds = len(hits["nine features"])
    print(f"\n{rounds:,} listeners over {len(per_family)} families, chance {chance:.3f}\n")
    print("| taste built from | precision@10 |")
    print("|---|---|")
    for name in variants:
        print(f"| {name} | {float(np.mean(hits[name])):.3f} |")

    best = max((k for k in variants if k.startswith("both")), key=lambda k: float(np.mean(hits[k])))
    print(f"\nbest mix: {best}\n")
    print(f"| family | n | nine features | {best} |")
    print("|---|---|---|---|")
    rows = sorted(per_family.items(), key=lambda kv: np.mean(kv[1][best]) - np.mean(kv[1]["nine features"]))
    for fam, got in rows:
        nine, both = float(np.mean(got["nine features"])), float(np.mean(got[best]))
        print(f"| {fam} | {len(got[best])} | {nine:.2f} | {both:.2f} |")
    return 0


def pick_distinct_artists(catalog, rows: np.ndarray, want: int, rng: np.random.Generator) -> np.ndarray | None:
    """`want` songs, no two by the same act, so nothing is learned and tested on the same artist."""
    order = rng.permutation(len(rows))
    seen: set[int] = set()
    out: list[int] = []
    for k in order:
        i = int(rows[k])
        code = int(catalog.artist_codes[i])
        if code in seen:
            continue
        seen.add(code)
        out.append(i)
        if len(out) == want:
            return np.asarray(out, dtype="int64")
    return None


if __name__ == "__main__":
    raise SystemExit(main())
