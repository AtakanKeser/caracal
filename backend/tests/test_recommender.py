import numpy as np

from caracal.recommender import TasteProfile, build_queue, describe_filters


def test_cold_start_queue_is_diverse_and_popular_leaning(catalog):
    q = build_queue(catalog, TasteProfile(), size=6, seed=1)
    assert len(q.items) == 6
    artists = [r.track.primary_artist for r in q.items]
    assert len(set(artists)) == 6  # one per artist
    assert q.pool_size == catalog.size and not q.relaxed
    assert all("popular" in r.reason for r in q.items)


def test_taste_vector_pulls_similar_tracks(catalog):
    jazz_idx = catalog.indices_for(["t100", "t101"])
    tp = TasteProfile(positive=catalog.vector_from_tracks(jazz_idx), liked_ids=["t100", "t101"])
    q = build_queue(catalog, tp, size=4, seed=3)
    fams = [r.track.families[0] for r in q.items]
    assert fams.count("jazz") >= 1
    assert any("you liked" in r.reason for r in q.items)


def test_dislikes_and_recent_plays_are_excluded(catalog):
    tp = TasteProfile(disliked_ids={"t000", "t001", "t002"}, recent_ids=["t010", "t011"])
    q = build_queue(catalog, tp, size=20, seed=0)
    ids = {r.track.id for r in q.items}
    assert not ids & {"t000", "t001", "t002", "t010", "t011"}


def test_filters_narrow_the_pool_and_relax_when_too_strict(catalog):
    strict = [
        {"feature": "genre", "op": "=", "value": "jazz"},
        {"feature": "year", "op": "between", "value": [1959, 1961]},
        {"feature": "tempo", "op": ">", "value": 999},  # impossible
    ]
    q = build_queue(catalog, TasteProfile(), filters=strict, size=3, seed=0)
    assert q.relaxed
    assert all(r.track.families == ["jazz"] and 1959 <= r.track.year <= 1961 for r in q.items)
    assert {f["feature"] for f in q.applied_filters} == {"genre", "year"}
    assert all("matches" in r.reason for r in q.items)

    # asking for more than the narrow pool holds relaxes one step further (genre only)
    q = build_queue(catalog, TasteProfile(), filters=strict, size=5, max_per_artist=3, seed=0)
    assert [f["feature"] for f in q.applied_filters] == ["genre"] and len(q.items) == 5

    # banned tracks count against the pool, so a fully played pool relaxes instead of going silent
    tp = TasteProfile(recent_ids=["t100", "t101", "t102"])
    q = build_queue(catalog, tp, filters=strict[:2], size=3, seed=0)
    assert q.relaxed and q.items and all(r.track.families == ["jazz"] for r in q.items)


def test_family_weights_bias_scores(catalog):
    tp = TasteProfile(family_weights={"turkish": 1.0}, regions={"turkish": 1.0})  # as build_profile derives it
    q = build_queue(catalog, tp, size=3, seed=0)
    assert sum(r.track.families == ["turkish"] for r in q.items) >= 1


def test_describe_filters():
    assert (
        describe_filters(
            [{"feature": "genre", "op": "=", "value": "rock"}, {"feature": "year", "op": "between", "value": [1980, 1989]}]
        )
        == "rock · 1980–1989"
    )
    assert describe_filters([]) == "anything"
    assert describe_filters([{"feature": "explicit", "op": "=", "value": False}]) == "clean"
    assert (
        describe_filters(
            [
                {"feature": "valence", "op": "<", "value": 0.35},
                {"feature": "genre", "op": "=", "value": "hip hop"},
                {"feature": "tempo", "op": ">=", "value": 120},
                {"feature": "liveness", "op": "between", "value": [0.1, 0.4]},
            ]
        )
        == "sad · hip hop · fast · liveness 0.1–0.4"
    )


def test_empty_pool_returns_no_items(catalog):
    tp = TasteProfile(disliked_ids=set(catalog.ids.tolist()))
    q = build_queue(catalog, tp, size=3)
    assert q.items == [] and q.pool_size == 0
    assert np.isfinite(0)
