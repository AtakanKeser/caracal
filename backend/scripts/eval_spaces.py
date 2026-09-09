"""kNN genre-family purity of an embedding space: the yardstick every new space must beat.

For a sample of labelled tracks, how many of the k nearest neighbours (cosine) share at least one
genre family with the query? Measured on the hot tier (popularity known), which is where
recommendations come from, and next to the chance level (random neighbours from the same pool), so
a number means something on its own.

Usage: uv run --directory backend python scripts/eval_spaces.py [--space data/features.npy] [--sample 4000] [--k 10]
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--space", type=Path, default=DATA / "features.npy", help="(N, d) unit vectors, catalog row order")
    ap.add_argument("--sample", type=int, default=4000)
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--pool", choices=["hot", "all"], default="hot")
    args = ap.parse_args()

    t0 = time.time()
    df = pd.read_parquet(DATA / "catalog.parquet", columns=["pop_known", "family_bits", "has_features"])
    families: list[str] = json.loads((DATA / "catalog_meta.json").read_text())["families"]
    X = np.load(args.space, mmap_mode="r")
    if X.shape[0] != len(df):
        raise SystemExit(f"{args.space} has {X.shape[0]} rows, the catalog has {len(df)}")
    bits = df["family_bits"].to_numpy(dtype=np.int64)
    pool = (bits != 0) & df["has_features"].to_numpy(dtype=bool)
    if args.pool == "hot":
        pool &= df["pop_known"].to_numpy(dtype=bool)
    pool_idx = np.flatnonzero(pool)
    rng = np.random.default_rng(args.seed)
    queries = rng.choice(pool_idx, size=min(args.sample, len(pool_idx)), replace=False)
    Xp = np.ascontiguousarray(X[pool_idx], dtype=np.float32)
    bits_p = bits[pool_idx]
    print(f"space {args.space.name} {X.shape[1]}-d  pool {len(pool_idx):,} labelled tracks  queries {len(queries):,}  k={args.k}")

    shares: list[float] = []
    per_family: dict[int, list[float]] = {}
    for start in range(0, len(queries), 256):
        q = queries[start : start + 256]
        sims = np.asarray(X[q], dtype=np.float32) @ Xp.T  # (b, pool)
        top = np.argpartition(-sims, args.k + 1, axis=1)[:, : args.k + 1]
        for row, qi in enumerate(q):
            nbrs = [pool_idx[j] for j in top[row]]
            nbrs = [n for n in nbrs if n != qi][: args.k]
            share = float(np.mean([(bits[n] & bits[qi]) != 0 for n in nbrs]))
            shares.append(share)
            for b in range(len(families)):
                if bits[qi] >> b & 1:
                    per_family.setdefault(b, []).append(share)

    # chance level: the same statistic with random neighbours from the pool
    chance = []
    for qi in queries[:1000]:
        rnd = rng.choice(bits_p, size=args.k)
        chance.append(float(np.mean((rnd & bits[qi]) != 0)))

    print(f"\npurity@{args.k}: {np.mean(shares):.3f}   chance: {np.mean(chance):.3f}   ({time.time() - t0:.0f}s)")
    print("\n| family | queries | purity |\n|---|---|---|")
    for b, vals in sorted(per_family.items(), key=lambda kv: -len(kv[1])):
        if len(vals) >= 100:
            print(f"| {families[b]} | {len(vals)} | {np.mean(vals):.3f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
