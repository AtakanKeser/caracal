"""scripts/plan_cards.py: the order the rebuilt catalog gets its cards in, and its cost."""

from __future__ import annotations

import pandas as pd
import plan_cards as pc


def test_every_language_s_most_listened_come_first_then_the_rest_by_listeners():
    cat = pd.DataFrame(
        {
            "id": [f"en{i}" for i in range(6)] + ["tr0", "tr1", "ja0", "x0"],
            "language": ["eng"] * 6 + ["tur", "tur", "jpn", ""],
            "listeners": [900, 800, 700, 600, 500, 400, 50, 40, 30, 20],
        }
    )
    order = pc.card_order(cat, floor=2)
    # two of each language first, in turn by rank; then English's rest by listeners
    assert list(order["id"]) == ["en0", "tr0", "ja0", "x0", "en1", "tr1", "en2", "en3", "en4", "en5"]
    assert list(order["position"]) == list(range(10)) and order["language"].iloc[3] == "unknown"


def test_cost_is_the_measured_tokens_at_the_model_s_price():
    # 1,000 songs on gpt-5-nano: 70k tokens in at $0.05/M, 86k out at $0.40/M; the Batch API halves it
    assert abs(pc.cost(1000, "gpt-5-nano", batch=False) - (0.0035 + 0.0344)) < 1e-9
    assert abs(pc.cost(1000, "gpt-5-nano", batch=True) - (0.0035 + 0.0344) / 2) < 1e-9
