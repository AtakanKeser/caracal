"""Region / artist affinity, progress-aware skips and the discovery slot."""

from collections import Counter

import numpy as np
import pytest
from build_catalog import region_for

from fennec.recommender import TasteProfile, _locale_regions, build_queue, score_all, skip_weight


def test_region_for_prefers_specific_markers():
    assert region_for(["turkish pop", "pop"]) == "turkish"
    assert region_for(["latin pop", "reggaeton"]) == "latin"
    assert region_for(["sertanejo universitario"]) == "brazilian"
    assert region_for(["k-pop", "pop"]) == "korean"
    assert region_for(["dance pop", "pop"]) == ""
    assert region_for([]) == ""
    # "rap metal" style substrings must not trigger a region by accident
    assert region_for(["rap metal", "nu metal"]) == ""


def test_locale_regions():
    assert _locale_regions("tr-TR") == ["turkish"]
    assert _locale_regions("pt_BR") == ["brazilian", "portuguese"]
    assert _locale_regions("en-US") == []
    assert _locale_regions(None) == []


def test_skip_weight_depends_on_progress():
    assert skip_weight(None) == pytest.approx(-0.35)
    assert skip_weight(0.0) == pytest.approx(-0.5)
    assert skip_weight(0.5) == pytest.approx(-0.25)
    assert skip_weight(0.9) == pytest.approx(0.2)  # nearly finished counts as a soft yes


def _mean_score(catalog, score, mask) -> float:
    return float(score[mask].mean())


def test_region_preference_lifts_own_region_and_sinks_others(catalog):
    rng = np.random.default_rng(0)
    tp = TasteProfile(regions={"turkish": 1.0})
    score = score_all(catalog, tp, rng)
    turkish = catalog.region_masks["turkish"]
    global_ = ~catalog.has_region
    other = catalog.has_region & ~turkish
    assert _mean_score(catalog, score, turkish) > _mean_score(catalog, score, global_)
    assert _mean_score(catalog, score, global_) > _mean_score(catalog, score, other)

    # no region information at all: regional tracks are pushed below the global mainstream
    cold = score_all(catalog, TasteProfile(), np.random.default_rng(0))
    assert _mean_score(catalog, cold, global_) > _mean_score(catalog, cold, catalog.has_region)

    # "world" listeners get no penalty anywhere
    world = score_all(catalog, TasteProfile(allow_all_regions=True), np.random.default_rng(0))
    assert abs(_mean_score(catalog, world, global_) - _mean_score(catalog, world, catalog.has_region)) < 0.5


def test_artist_affinity_and_fatigue(catalog):
    queen = int(catalog.artist_codes[catalog.id_to_idx["t000"]])
    rng = np.random.default_rng(0)
    loved = score_all(catalog, TasteProfile(artist_affinity={queen: 1.0}), rng)
    tired = score_all(catalog, TasteProfile(recent_artists=Counter({queen: 3})), np.random.default_rng(0))
    base = score_all(catalog, TasteProfile(), np.random.default_rng(0))
    mask = catalog.artist_codes == queen
    assert loved[mask].mean() > base[mask].mean() + 0.3
    assert tired[mask].mean() < base[mask].mean() - 0.3

    q = build_queue(catalog, TasteProfile(artist_affinity={queen: 1.0}, signal_count=1), size=3, seed=0)
    assert q.items[0].track.primary_artist == "Queen"
    assert "more from Queen" in q.items[0].reason


def test_discovery_slot_appears_once_the_listener_is_known(catalog):
    jazz_idx = catalog.indices_for(["t100", "t101"])
    tp = TasteProfile(
        positive=catalog.vector_from_tracks(jazz_idx),
        family_weights={"jazz": 1.0},
        liked_ids=["t100", "t101"],
        signal_count=6,
    )
    q = build_queue(catalog, tp, size=5, seed=2)
    explore = [r for r in q.items if r.explore]
    assert len(explore) == 1
    assert "jazz" not in explore[0].track.families
    assert "detour" in explore[0].reason
    assert explore[0] is q.items[-1]

    # not yet with only a couple of signals, and never inside a steered (filtered) queue
    tp.signal_count = 2
    assert not any(r.explore for r in build_queue(catalog, tp, size=5, seed=2).items)
    tp.signal_count = 10
    steered = build_queue(catalog, tp, filters=[{"feature": "genre", "op": "=", "value": "jazz"}], size=3, seed=2)
    assert not any(r.explore for r in steered.items)


def test_near_duplicates_are_not_queued_together(catalog):
    tp = TasteProfile()
    q = build_queue(catalog, tp, size=8, max_per_artist=3, seed=4)
    idx = catalog.indices_for([r.track.id for r in q.items])
    sims = catalog.X[idx] @ catalog.X[idx].T
    np.fill_diagonal(sims, 0)
    assert sims.max() <= 0.985 + 1e-6
