"""Is what the previews measured better than the features the datasets came with?

The nine dataset features carry genre weakly: on the hot tier, six of a track's ten nearest
neighbours belong to a different family. This asks the same question of the CLAP space, over exactly
the same songs — the ones that have both — so the answer is about the space and not about which
tracks each one happens to cover.

Usage: uv run --group ml --directory backend python scripts/eval_audio.py
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import select

from caracal.db import TrackAudio, get_session

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"


def purity(vectors: np.ndarray, bits: np.ndarray, k: int) -> tuple[float, float]:
    """Share of the k nearest neighbours that share a genre family, and the same for random ones."""
    unit = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
    sims = unit @ unit.T
    np.fill_diagonal(sims, -np.inf)
    order = np.argsort(-sims, axis=1)[:, :k]
    shares = [float(np.mean((bits[row] & bits[i]) != 0)) for i, row in enumerate(order)]
    rng = np.random.default_rng(0)
    chance = [float(np.mean((bits[rng.choice(len(bits), k)] & bits[i]) != 0)) for i in range(len(bits))]
    return float(np.mean(shares)), float(np.mean(chance))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--only", default="", help="measure only the track ids in this file, one per line")
    args = ap.parse_args()

    session = next(get_session())
    rows = session.execute(select(TrackAudio).where(TrackAudio.ok, TrackAudio.embedding.is_not(None))).scalars().all()
    heard = {r.track_id: np.frombuffer(r.embedding, dtype="float16").astype("float32") for r in rows}
    if args.only:
        chosen = {t.strip() for t in Path(args.only).read_text().splitlines() if t.strip()}
        heard = {t: v for t, v in heard.items() if t in chosen}
    print(f"{len(heard):,} songs listened to")

    df = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "name", "primary_artist", "family_bits", "has_features"])
    df = df[df["id"].isin(heard) & (df["family_bits"] != 0)].reset_index(drop=True)
    print(f"{len(df):,} of them have a genre family to check against")
    if len(df) < 50:
        print("too few to measure; listen to more first")
        return 0

    nine = np.load(DATA / "features.npy", mmap_mode="r")
    catalog_ids = pd.read_parquet(DATA / "catalog.parquet", columns=["id"])["id"]
    row_of = {t: i for i, t in enumerate(catalog_ids)}
    with_nine = df[df["has_features"]].reset_index(drop=True)
    old = np.asarray([nine[row_of[t]] for t in with_nine["id"]], dtype="float32")
    new_on_same = np.asarray([heard[t] for t in with_nine["id"]], dtype="float32")
    new_all = np.asarray([heard[t] for t in df["id"]], dtype="float32")

    print(f"\n| space | songs | purity@{args.k} | chance |\n|---|---|---|---|")
    for label, vectors, subset in (
        ("nine dataset features", old, with_nine),
        ("CLAP, same songs", new_on_same, with_nine),
        ("CLAP, every song listened to", new_all, df),
    ):
        got, chance = purity(vectors, subset["family_bits"].to_numpy(dtype=np.int64), args.k)
        print(f"| {label} | {len(subset):,} | {got:.3f} | {chance:.3f} |")

    # what a neighbourhood looks like, which a number cannot show
    # which families the two spaces disagree about, since one number cannot say where the difference is
    if len(with_nine) >= 100:
        import json as _json

        families = _json.loads((DATA / "catalog_meta.json").read_text())["families"]
        bits9 = with_nine["family_bits"].to_numpy(dtype=np.int64)
        per = []
        for vectors in (old, new_on_same):
            unit = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
            sims = unit @ unit.T
            np.fill_diagonal(sims, -np.inf)
            order = np.argsort(-sims, axis=1)[:, : args.k]
            per.append([float(np.mean((bits9[row] & bits9[i]) != 0)) for i, row in enumerate(order)])
        table = []
        for b, fam in enumerate(families):
            inside = np.flatnonzero((bits9 >> b & 1) == 1)
            if len(inside) >= 25:
                table.append(
                    (fam, len(inside), float(np.mean([per[0][i] for i in inside])), float(np.mean([per[1][i] for i in inside])))
                )
        table.sort(key=lambda r: r[3] - r[2])
        print("\n| family | songs | nine | CLAP | difference |\n|---|---|---|---|---|")
        for fam, n, a, b_ in table:
            print(f"| {fam} | {n} | {a:.2f} | {b_:.2f} | {b_ - a:+.2f} |")

    print("\nnearest neighbours in the CLAP space:")
    unit = new_all / np.maximum(np.linalg.norm(new_all, axis=1, keepdims=True), 1e-9)
    sims = unit @ unit.T
    np.fill_diagonal(sims, -np.inf)
    for i in [0, len(df) // 3, 2 * len(df) // 3]:
        near = np.argsort(-sims[i])[:3]
        here = df.iloc[i]
        print(
            f"  {here['name'][:28]:<28} {here['primary_artist'][:16]:<16} -> "
            + " | ".join(f"{df.iloc[j]['name'][:22]} ({df.iloc[j]['primary_artist'][:14]})" for j in near)
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
