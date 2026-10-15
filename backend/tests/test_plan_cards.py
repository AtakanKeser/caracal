"""scripts/plan_cards.py: the order the rebuilt catalog gets its cards in, and its cost."""

from __future__ import annotations

import pandas as pd
import plan_cards as pc


def test_languages_advance_side_by_side_at_the_root_of_their_size():
    english = [f"en{i:03d}" for i in range(100)]
    cat = pd.DataFrame(
        {
            "id": english + ["tr0", "tr1", "tr2", "tr3"],
            "language": ["eng"] * 100 + ["tur"] * 4,
            "listeners": list(range(1000, 900, -1)) + [5, 4, 3, 2],
        }
    )
    order = pc.card_order(cat)
    first = order.head(12)
    # English has 25 times Turkish's records and gets 5 times its cards: 10 and 2 of the first 12
    assert (first["language"] == "eng").sum() == 10 and (first["language"] == "tur").sum() == 2
    assert list(order.loc[order["language"] == "tur", "id"]) == ["tr0", "tr1", "tr2", "tr3"]  # by listeners
    assert list(order["position"]) == list(range(104))


def test_cost_is_the_measured_tokens_at_the_model_s_price():
    # 1,000 songs on gpt-5.4-nano: 57k tokens in at $0.20/M, 53k out at $1.25/M; the Batch API halves it
    assert abs(pc.cost(1000, "gpt-5.4-nano", batch=False) - (0.0114 + 0.06625)) < 1e-9
    assert abs(pc.cost(1000, "gpt-5.4-nano", batch=True) - (0.0114 + 0.06625) / 2) < 1e-9
