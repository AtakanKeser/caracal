"""The order in which the rebuilt catalog's songs get their cards, and what each budget would cost.

The cards in use were written from Spotify-derived names, years and genres, and their coverage is
Spotify's popularity itself (the 2026-09-12 architecture note found the carded set equal to the
pop_known set). The rebuilt catalog's cards are to be written from its own CC0 fields by
scripts/enrich_cards.py, in an order that does not rebuild that bias: each language's songs by
listeners, the languages advancing side by side at the square root of their size. English, with a
hundred times Turkish's records, gets ten times its cards at any budget, where an order by listeners
would give it all of a small one and equal turns would give it next to nothing (a floor of 2,000 a
language left English 0 % of the first 100,000 across the rebuild's 230 languages).

Nothing is asked of a model here. Output: data/mb/card_order.parquet (id, position, language), and a
table of what each budget covers per language and costs on gpt-5.4-nano, with the 57 input and 53
output tokens per song the first 100,000 cards of the rebuilt catalog took (2026-10-15: $3.90 in
batch). gpt-5-nano is not priced here: it reasons, and its reasoning is billed as output (646 tokens
a song at its default effort, 2026-09-09), and at minimal effort it called 94 % of the history's
songs unknown where gpt-5.4-nano called 21 % (docs/evals.md).

Usage: uv run python scripts/plan_cards.py
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from llm_answers import PRICES

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "data" / "mb" / "catalog.parquet"
TOKENS_IN, TOKENS_OUT = 57, 53  # per song: gpt-5.4-nano's first 100,000 cards of the rebuilt catalog
BUDGETS = (100_000, 200_000, 500_000)
MODELS = ("gpt-5.4-nano",)


def card_order(catalog: pd.DataFrame) -> pd.DataFrame:
    """Every record once: by its rank within its language over the square root of the language's size,
    so that under any budget each language has carded about that root's share of its most listened."""
    df = catalog[["id", "language", "listeners"]].copy()
    df["language"] = df["language"].replace("", "unknown")
    df = df.sort_values(["listeners", "id"], ascending=[False, True])
    df["rank_in_language"] = df.groupby("language").cumcount()
    df["key"] = df["rank_in_language"] / np.sqrt(df.groupby("language")["id"].transform("size"))
    order = df.sort_values(["key", "listeners", "id"], ascending=[True, False, True], ignore_index=True)
    order["position"] = np.arange(len(order))
    return order[["id", "position", "language", "listeners"]]


def cost(songs: int, model: str, batch: bool) -> float:
    p_in, p_out = PRICES[model]
    dollars = songs * (TOKENS_IN * p_in + TOKENS_OUT * p_out) / 1e6
    return dollars / 2 if batch else dollars


def report(order: pd.DataFrame, budgets=BUDGETS) -> str:
    sizes = order["language"].value_counts()
    smaller = [lang for lang in ("Turkish", "Korean", "Hindi", "Chinese", "tur", "kor", "hin", "zho") if lang in sizes.index]
    top = list(dict.fromkeys([*sizes.index[:8], *smaller]))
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
    ap.parse_args()
    catalog = pd.read_parquet(CATALOG, columns=["id", "language", "listeners"])
    order = card_order(catalog)
    order.to_parquet(CATALOG.with_name("card_order.parquet"), index=False)
    print(report(order))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
