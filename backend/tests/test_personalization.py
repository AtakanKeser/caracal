"""Region / artist affinity, progress-aware skips and the discovery slot.

Two of the scorer's terms are asserted here to the decimal rather than by comparing mean scores over
the fixture: language equality and the popularity mask. Both were wrong by less than the fixture's
own noise (its popularities are random over 20..95, worth up to 1.5 points to a cold listener, while
the region lift is 0.1), so a mean comparison could not tell a fixed scorer from a broken one.
"""

from collections import Counter

import numpy as np
import pytest
from build_catalog import region_for, region_from_text
from conftest import _rows, write_catalog

from caracal import catalog as catalog_mod
from caracal.recommender import (
    W_COLD_OBSCURE,
    W_POP,
    W_RAND,
    W_REGION_BONUS,
    W_REGION_DECLARED,
    TasteProfile,
    _region_caps,
    build_queue,
    merge_region_votes,
    score_all,
    skip_weight,
)


def _without_noise(catalog, tp, seed: int = 0) -> np.ndarray:
    """score_all without its one random term, so two different rows can be compared exactly.

    W_RAND is drawn once, at the end of score_all, from a generator nothing else touches, so the same
    seed reproduces it exactly and it subtracts out.
    """
    score = score_all(catalog, tp, np.random.default_rng(seed))
    return score - W_RAND * np.random.default_rng(seed).random(catalog.size, dtype="float32")


# id, popularity, pop_known, region: copies of one song differing only in what each pair isolates
TWINS = (
    ("c_hit", 100, True, ""),  # measured, and everybody plays it
    ("c_flop", 0, True, ""),  # measured, and nobody does
    ("c_unmeasured", 0, False, ""),  # a 0 that means "nobody counted", not "nobody listens"
    ("c_global", 50, True, ""),  # no region tag: the anglophone mainstream
    ("c_tagged", 50, True, "turkish"),  # the same song, tagged
)


@pytest.fixture()
def twin_catalog(tmp_path) -> catalog_mod.Catalog:
    """The fixture catalog plus five copies of one song, identical in every audio feature and every
    other column, and a language on every row (the shared fixture has none)."""
    rows = [dict(r, pop_known=True, language="turkish" if r["region"] == "turkish" else "english") for r in _rows()]
    base = rows[0]
    for tid, popularity, pop_known, region in TWINS:
        rows.append(
            dict(
                base,
                id=tid,
                name=f"twin {tid}",
                popularity=popularity,
                pop_known=pop_known,
                region=region,
                language="turkish" if region == "turkish" else "english",
            )
        )
    return catalog_mod.Catalog(write_catalog(tmp_path / "twins", rows))


def test_region_for_prefers_specific_markers():
    assert region_for(["turkish pop", "pop"]) == "turkish"
    assert region_for(["latin pop", "reggaeton"]) == "latin"
    assert region_for(["sertanejo universitario"]) == "brazilian"
    assert region_for(["k-pop", "pop"]) == "korean"
    assert region_for(["dance pop", "pop"]) == ""
    assert region_for([]) == ""
    # "rap metal" style substrings must not trigger a region by accident
    assert region_for(["rap metal", "nu metal"]) == ""


def test_skip_weight_depends_on_progress():
    assert skip_weight(None) == pytest.approx(-0.35)
    assert skip_weight(0.0) == pytest.approx(-0.5)
    assert skip_weight(0.5) == pytest.approx(-0.25)
    assert skip_weight(0.9) == pytest.approx(0.2)  # nearly finished counts as a soft yes


def test_region_preference_lifts_own_region_and_sinks_nothing(catalog):
    """Asking for a region lifts it. Nothing pays for that lift.

    This test used to assert two more things, and they were the bug. It asserted that the untagged
    mainstream outscored every region the listener had not asked for, and — the line that made it
    explicit — that for a listener we know nothing about "all regional music is pushed below the
    anglophone mainstream". The catalog has no "global" region: 85.2 % of rows (1,867,718 of
    2,192,339) simply carry no tag, and that untagged mass is the anglophone mainstream. So a penalty
    on tagged rows was a standing penalty on every language except English, applied to listeners who
    had said nothing at all, at -0.6 — worth more than the best card match in the system (0.8).
    """
    plain = _without_noise(catalog, TasteProfile())
    turkish = catalog.region_masks["turkish"]
    asked = _without_noise(catalog, TasteProfile(regions={"turkish": 1.0}))
    assert np.allclose(asked[turkish] - plain[turkish], W_REGION_DECLARED, atol=1e-5)
    assert np.array_equal(asked[~turkish], plain[~turkish])  # every other language stayed put

    # once the listener's own plays back the region, the declared lift grows to the earned one
    confirmed = _without_noise(catalog, TasteProfile(regions={"turkish": 1.0}, region_evidence={"turkish": 1.0}))
    assert np.allclose(confirmed[turkish] - plain[turkish], W_REGION_BONUS, atol=1e-5)
    assert np.array_equal(confirmed[~turkish], plain[~turkish])

    # "world" is no longer a discount on a penalty, because there is none: it scores like any
    # listener who has expressed no region, and only lifts the per-region share caps
    assert np.array_equal(_without_noise(catalog, TasteProfile(allow_all_regions=True)), plain)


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


def test_region_from_text_reads_scripts_and_vocabulary():
    assert region_from_text("Kupa Kızı Ve Sinek Valesi", "Teoman") == "turkish"
    assert region_from_text("Anochece / Manifiesto", "Nach") == ""  # no distinctive words: stays global
    assert region_from_text("La Vie En Rose", "Édith Piaf") == "french"
    assert region_from_text("Bir Kadın Çizeceksin", "maNga") == "turkish"
    assert region_from_text("Corazón sin cara", "Prince Royce") == "latin"
    assert region_from_text("Não Quero Dinheiro", "Tim Maia") == "brazilian"
    assert region_from_text("Je t'aime moi non plus", "Serge Gainsbourg") == "french"
    assert region_from_text("Ich will nicht", "Rammstein") == "german"
    assert region_from_text("夜に駆ける", "YOASOBI") == "japanese"
    assert region_from_text("Smells Like Teen Spirit", "Nirvana") == ""


def test_region_quota_mixes_global_music_until_confirmed(catalog):
    turkish = catalog.region_masks["turkish"]
    # locale only: at most 60 % of the queue from the region, the rest global
    q = build_queue(catalog, TasteProfile(regions={"turkish": 1.0}), size=5, max_per_artist=3, seed=0)
    assert sum(turkish[catalog.id_to_idx[r.track.id]] for r in q.items) <= 3
    cold_count = sum(turkish[catalog.id_to_idx[r.track.id]] for r in q.items)
    # confirmed by listening: the quota opens up (the tiny fixture's near-duplicate songs cap the count)
    confirmed = TasteProfile(regions={"turkish": 1.0}, region_evidence={"turkish": 2.0})
    q = build_queue(catalog, confirmed, size=5, max_per_artist=3, seed=0)
    assert sum(turkish[catalog.id_to_idx[r.track.id]] for r in q.items) >= cold_count
    assert _region_caps(TasteProfile(regions={"turkish": 1.0}), 5) == {"turkish": 3}
    assert _region_caps(confirmed, 5) == {"turkish": 5}
    assert _region_caps(TasteProfile(regions={"turkish": 1.0}, allow_all_regions=True), 5) == {}
    # a steered queue still fills up even though every match is regional
    steered = build_queue(
        catalog,
        TasteProfile(regions={"turkish": 1.0}),
        filters=[{"feature": "genre", "op": "=", "value": "turkish"}],
        size=5,
        max_per_artist=3,
        seed=0,
    )
    assert len(steered.items) == 5


def test_unasked_regions_need_real_evidence():
    seeded = {"turkish": 1.0}
    # two passive completions of Spanish songs (0.25 each) are not enough
    assert merge_region_votes(seeded, {"latin": 0.5}) == {"turkish": 1.0}
    # one like is
    assert merge_region_votes(seeded, {"latin": 1.0}) == {"turkish": 1.0, "latin": 0.5}
    # early skips of Turkish songs weaken, and can eventually remove, a seeded region
    assert merge_region_votes(seeded, {"turkish": -0.4})["turkish"] == pytest.approx(0.6)
    assert merge_region_votes(seeded, {"turkish": -1.0}) == {}


def test_a_region_tag_costs_a_song_nothing(twin_catalog):
    """All languages are heard on equal terms: two copies of one song, one tagged Turkish and one
    untagged, score identically for a listener who has said nothing.

    The tag was never evidence about a song, only about whose music needed permission — Turkish is
    7,336 catalog rows (0.335 %) against 17.3 % of what this app actually queues.
    """
    idx = twin_catalog.id_to_idx
    cold = _without_noise(twin_catalog, TasteProfile())
    assert cold[idx["c_tagged"]] == pytest.approx(cold[idx["c_global"]], abs=1e-5)

    # and when the lift is asked for it moves the tagged twin up, never the untagged one down
    asked = _without_noise(twin_catalog, TasteProfile(regions={"turkish": 1.0}))
    assert asked[idx["c_global"]] == pytest.approx(cold[idx["c_global"]], abs=1e-5)
    assert asked[idx["c_tagged"]] - asked[idx["c_global"]] == pytest.approx(W_REGION_DECLARED, abs=1e-5)


def test_popularity_is_read_only_where_it_was_measured(twin_catalog):
    """ "Nobody measured it" and "nobody listens to it" are different claims about a song.

    All 1,909,475 rows with pop_known False sit at popularity exactly 0, inside the 87.3 % of the
    catalog that does, so unmasked the scorer read the two as one and a cold listener started an
    unmeasured song 1.1 points behind a popularity-100 one (0.3 + 0.3 reward, 0.5 obscurity penalty)
    — more than the best card match in the system is worth (0.8). The twins differ in nothing else.
    """
    idx = twin_catalog.id_to_idx
    cold = _without_noise(twin_catalog, TasteProfile())
    hit, flop, unmeasured = (cold[idx[t]] for t in ("c_hit", "c_flop", "c_unmeasured"))
    # no reward: a cold queue leans on popularity twice, and the unmeasured song collects neither
    assert hit - unmeasured == pytest.approx(2 * W_POP, abs=1e-5)
    # and, the half that was wrong, no penalty: the measured flop carries the obscurity term alone
    assert unmeasured - flop == pytest.approx(W_COLD_OBSCURE, abs=1e-5)

    # once the listener is known the doubled cold lean and its penalty both go, leaving one W_POP
    warm = _without_noise(twin_catalog, TasteProfile(positive=twin_catalog.X[idx["c_hit"]]))
    assert warm[idx["c_hit"]] - warm[idx["c_unmeasured"]] == pytest.approx(W_POP, abs=1e-5)
    assert warm[idx["c_unmeasured"]] == pytest.approx(warm[idx["c_flop"]], abs=1e-5)


def test_an_explicit_language_is_still_a_condition(twin_catalog):
    """A lift is how a preference is expressed. A language a listener names is not a preference.

    "türkçe rap" asked and answered with English rap is not a softer answer, it is a wrong one, so
    the language filter stays a hard mask over the pool and _relax never drops it (HARD_FEATURES).
    """
    q = build_queue(
        twin_catalog, TasteProfile(), filters=[{"feature": "language", "op": "=", "value": "Turkish"}], size=3, seed=0
    )
    languages = {twin_catalog.language[twin_catalog.id_to_idx[r.track.id]] for r in q.items}
    assert len(q.items) == 3 and languages == {"turkish"}
    assert not q.dropped


def test_a_song_is_queued_once_whatever_versions_and_credits_it_has(tmp_path):
    """The rebuilt catalog has no audio to tell two versions of a song apart, and two credits are two
    artists to the one-per-artist rule ("Smashing Pumpkins", "The Smashing Pumpkins"): its song key
    keeps one of them."""

    def queue_with(same_song: bool) -> list[str]:
        rows = _rows()
        for r in rows:
            r["song_key"], r["popularity"] = r["id"], 10
        a, b = rows[0], rows[-1]  # different families, so the audio rule cannot be what keeps one out
        a.update(popularity=100, primary_artist="Smashing Pumpkins", artists=["Smashing Pumpkins"], artist_ids=["sp1"])
        b.update(popularity=100, primary_artist="The Smashing Pumpkins", artists=["The Smashing Pumpkins"], artist_ids=["sp2"])
        if same_song:
            a["song_key"] = b["song_key"] = "smashingpumpkins|today"
        cat = catalog_mod.Catalog(write_catalog(tmp_path / f"songs-{same_song}", rows))
        ids = [r.track.id for r in build_queue(cat, TasteProfile(), size=8, seed=0).items]
        return [t for t in (a["id"], b["id"]) if t in ids]

    assert len(queue_with(same_song=False)) == 2
    assert len(queue_with(same_song=True)) == 1
