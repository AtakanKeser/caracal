"""The order in which the rebuilt catalog's songs get their cards, and what each budget would cost.

The cards in use were written from Spotify-derived names, years and genres, and their coverage is
Spotify's popularity itself (the 2026-09-12 architecture note found the carded set equal to the
pop_known set). The rebuilt catalog's cards are to be written from its own CC0 fields by
scripts/enrich_cards.py, in an order that does not rebuild that bias: every language's most listened
songs first, up to FLOOR of each, then everything else by listeners. A listener asking for Turkish
or Japanese songs then finds cards for them at any budget, and English still gets most of a large one.

Nothing is asked of a model here. Output: data/mb/card_order.parquet (id, position, language), and a
table of what each budget covers per language and costs, with the measured 70 input and 86 output
tokens per song, on the models the card pilot compares.

Usage: uv run python scripts/plan_cards.py [--floor N]
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from llm_answers import PRICES

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "data" / "mb" / "catalog.parquet"
FLOOR = 2000
TOKENS_IN, TOKENS_OUT = 70, 86  # per song, measured on gpt-5.4-nano cards (2026-09-09)
BUDGETS = (100_000, 200_000, 500_000)
MODELS = ("gpt-5-nano", "gpt-5.4-nano")


def card_order(catalog: pd.DataFrame, floor: int = FLOOR) -> pd.DataFrame:
    """Every record once: each language's first `floor` by listeners, taken in turn across languages,
    then the rest by listeners."""
    df = catalog[["id", "language", "listeners"]].copy()
    df["language"] = df["language"].replace("", "unknown")
    df = df.sort_values(["listeners", "id"], ascending=[False, True])
    df["rank_in_language"] = df.groupby("language").cumcount()
    head = df[df["rank_in_language"] < floor].sort_values(["rank_in_language", "listeners"], ascending=[True, False])
    tail = df[df["rank_in_language"] >= floor]
    order = pd.concat([head, tail], ignore_index=True)
    order["position"] = np.arange(len(order))
    return order[["id", "position", "language", "listeners"]]


def cost(songs: int, model: str, batch: bool) -> float:
    p_in, p_out = PRICES[model]
    dollars = songs * (TOKENS_IN * p_in + TOKENS_OUT * p_out) / 1e6
    return dollars / 2 if batch else dollars


def report(order: pd.DataFrame, budgets=BUDGETS) -> str:
    sizes = order["language"].value_counts()
    top = list(sizes.index[:12])
    lines = [
        f"records {len(order):,}; languages {len(sizes):,}",
        "",
        "| budget | " + " | ".join(top) + " | cost (" + ", ".join(f"{m} batch" for m in MODELS) + ") |",
        "|---:|" + "---:|" * len(top) + "---|",
    ]
    for b in (*budgets, len(order)):
        got = order.head(b)["language"].value_counts()
        cells = [f"{100 * got.get(lang, 0) / sizes[lang]:.0f}%" for lang in top]
        dollars = ", ".join(f"${cost(min(b, len(order)), m, batch=True):,.2f}" for m in MODELS)
        lines.append(f"| {min(b, len(order)):,} | " + " | ".join(cells) + f" | {dollars} |")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--floor", type=int, default=FLOOR)
    args = ap.parse_args()
    catalog = pd.read_parquet(CATALOG, columns=["id", "language", "listeners"])
    order = card_order(catalog, args.floor)
    order.to_parquet(CATALOG.with_name("card_order.parquet"), index=False)
    print(report(order))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
