"""scripts/measure_scope.py: a per-language floor under the listener threshold."""

from __future__ import annotations

import pandas as pd
from measure_scope import with_floor


def test_a_language_keeps_its_most_listened_songs_below_the_threshold():
    df = pd.DataFrame(
        {
            "language": ["eng", "eng", "eng", "tur", "tur", "tur"],
            "listeners": [100, 50, 1, 2, 1, 1],
        }
    )
    assert list(with_floor(df, 3, 0)) == [True, True, False, False, False, False]
    # with a floor of two, Turkish keeps its two most listened though none reaches three listeners
    assert list(with_floor(df, 3, 2)) == [True, True, False, True, True, False]
