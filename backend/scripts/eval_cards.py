"""Can a request reach the right song through its card? The Phase 1 acceptance measurement.

The ask suite names, for its theme, occasion and list scenarios, songs a good answer would contain.
This asks a narrower question than eval_chat.py: forget filters and the queue, just embed the
listener's sentence and the cards and see whether an expected song is among the nearest cards. That
isolates what the text index can do from what the rest of the pipeline does with it.

Reported as recall@k: the share of scenarios where at least one expected song is in the top k.

Usage: uv run --group ml --directory backend python scripts/eval_cards.py [--kinds theme,occasion,list] [--k 5,20,50]
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from caracal.catalog import fold

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
SUITE = Path(__file__).resolve().parents[1] / "evals" / "asks.yaml"


def expected_rows(df: pd.DataFrame, wants: list[str]) -> dict[str, np.ndarray]:
    """Catalog rows matching each "name|artist" pattern the suite expects."""
    names, artists = df["name_folded"], df["artist_folded"]
    out: dict[str, np.ndarray] = {}
    for want in wants:
        name, _, artist = want.partition("|")
        mask = names.str.contains(fold(name), regex=False)
        if artist:
            mask &= artists.str.contains(fold(artist), regex=False)
        idx = np.flatnonzero(mask.to_numpy())
        if len(idx):
            out[want] = idx
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", default="hot")
    ap.add_argument("--kinds", default="theme,occasion,list")
    ap.add_argument("--k", default="5,20,50")
    ap.add_argument("--suite", type=Path, default=SUITE)
    ap.add_argument("--show", type=int, default=3, help="how many top cards to print per scenario")
    args = ap.parse_args()

    ks = [int(k) for k in args.k.split(",")]
    meta = json.loads((DATA / "cards_meta.json").read_text())
    cards = pd.read_parquet(DATA / f"cards_{args.tier}.parquet")
    X = np.load(DATA / f"card_vectors_{args.tier}.f16.npy", mmap_mode="r")
    cat = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "name", "primary_artist"])
    cat = cat.set_index("id").loc[cards["id"]].reset_index()
    cat["name_folded"] = cat["name"].map(fold)
    cat["artist_folded"] = cat["primary_artist"].map(fold)
    # the same rule the app applies: a question about what a song is about is asked only of cards
    # that say what a song is about
    known = cards["knowledge"].to_numpy(dtype=bool) if "knowledge" in cards.columns else np.ones(len(cards), bool)
    searchable = np.flatnonzero(known) if known.any() else np.arange(len(cards))
    print(f"index: {len(cards):,} cards, {len(searchable):,} of them carrying knowledge, {meta['model']} v{meta['card_version']}")

    scenarios = [s for s in yaml.safe_load(args.suite.read_text()) if s["kind"] in set(args.kinds.split(","))]
    scenarios = [s for s in scenarios if "any_of_tracks" in s.get("expect", {}).get("queue", {})]

    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(meta["model"])
    queries = [s["turns"][-1] for s in scenarios]
    Q = model.encode([f"query: {q}" for q in queries], normalize_embeddings=True).astype("float32")
    sims = Q @ np.asarray(X[searchable], dtype="float32").T

    hits: dict[str, dict[int, int]] = defaultdict(lambda: dict.fromkeys(ks, 0))
    totals: dict[str, int] = defaultdict(int)
    misses: list[tuple[str, str, str]] = []
    for s, row in zip(scenarios, sims, strict=True):
        wanted = expected_rows(cat, s["expect"]["queue"]["any_of_tracks"])
        totals[s["kind"]] += 1
        order = searchable[np.argsort(-row)]
        found_at = None
        if wanted:
            targets = np.concatenate(list(wanted.values()))
            rank = {int(i): r for r, i in enumerate(order[: max(ks)])}
            ranks = [rank[int(t)] for t in targets if int(t) in rank]
            found_at = min(ranks) if ranks else None
        for k in ks:
            if found_at is not None and found_at < k:
                hits[s["kind"]][k] += 1
        if found_at is None or found_at >= ks[0]:
            top = ", ".join(
                f"{cat.iloc[int(i)]['name'][:26]} — {cat.iloc[int(i)]['primary_artist'][:16]}" for i in order[: args.show]
            )
            state = "not in the catalog" if not wanted else (f"best at #{found_at + 1}" if found_at is not None else "not in top")
            misses.append((s["id"], f"{s['turns'][-1]} [{state}]", top))

    print("\n| kind | scenarios | " + " | ".join(f"recall@{k}" for k in ks) + " |")
    print("|---|---|" + "---|" * len(ks))
    tot = dict.fromkeys(ks, 0)
    for kind in sorted(totals):
        n = totals[kind]
        cells = " | ".join(f"{hits[kind][k]}/{n} ({hits[kind][k] / n:.0%})" for k in ks)
        for k in ks:
            tot[k] += hits[kind][k]
        print(f"| {kind} | {n} | {cells} |")
    n = sum(totals.values())
    print(f"| **all** | {n} | " + " | ".join(f"**{tot[k]}/{n} ({tot[k] / n:.0%})**" for k in ks) + " |")

    if misses:
        print(f"\nnot in top {ks[0]}:")
        for sid, q, top in misses:
            print(f"  {sid:<12} {q}\n{'':15}top: {top}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
