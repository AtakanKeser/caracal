import numpy as np
from caracal.recommender import build_queue, TasteProfile


def test_exclude_unknown_feature_empties_catalog(catalog):
    # an exclusion over a feature the catalog cannot check
    f = [{"feature": "mood", "op": "=", "value": "sad", "exclude": True}]
    print("mask sum unknown-feature exclude:", int(catalog.filter_mask(f).sum()), "of", catalog.size)
    assert int(catalog.filter_mask(f).sum()) == catalog.size, "unknown feature should be ignored"


def test_exclude_unparseable_value_empties_catalog(catalog):
    f = [{"feature": "tempo", "op": "=", "value": "fast", "exclude": True}]
    print("mask sum bad-value exclude:", int(catalog.filter_mask(f).sum()), "of", catalog.size)
    assert int(catalog.filter_mask(f).sum()) == catalog.size


def test_queue_empty_from_bad_exclude(catalog):
    tp = TasteProfile()
    r = build_queue(catalog, tp, [{"feature": "genre", "op": "=", "value": "rock"},
                                  {"feature": "mood", "op": "=", "value": "sad", "exclude": True}], size=8)
    print("items:", len(r.items), "pool:", r.pool_size, "dropped:", r.dropped)
    assert len(r.items) > 0


def test_relax_drops_soft_without_helping(catalog):
    tp = TasteProfile()
    # a hard genre filter that yields a tiny pool + soft leans
    fs = [
        {"feature": "artist", "op": "=", "value": "Adele"},
        {"feature": "genre", "op": "=", "value": "jazz", "soft": True},
        {"feature": "energy", "op": ">", "value": 0.9, "soft": True},
    ]
    r = build_queue(catalog, tp, fs, size=8)
    print("pool:", r.pool_size, "dropped:", r.dropped, "applied:", r.applied_filters)
    assert r.dropped == []
