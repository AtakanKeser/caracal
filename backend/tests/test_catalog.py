import numpy as np


def test_search_finds_by_name_and_artist(catalog):
    hits = catalog.search("queen anthem")
    assert hits and hits[0].primary_artist == "Queen"
    hits = catalog.search("sezen")
    assert hits and all(h.primary_artist == "Sezen Aksu" for h in hits)


def test_search_ignores_filler_words(catalog):
    hits = catalog.search("play the queen anthem by queen")
    assert hits and hits[0].name == "Queen anthem"


def test_search_fuzzy_fallback_handles_typos(catalog):
    hits = catalog.search("radiohaed anthm")
    assert hits and hits[0].primary_artist == "Radiohead"


def test_genre_mask_resolves_aliases(catalog):
    assert catalog.resolve_family("rap") == "hip hop"
    assert catalog.genre_mask("rap").sum() == 6
    assert catalog.genre_mask("türkçe").sum() == 6
    # raw genre substring when no family matches
    assert catalog.genre_mask("jazz sub").sum() == 6


def test_filter_mask_combines_rules(catalog):
    m = catalog.filter_mask(
        [
            {"feature": "genre", "op": "=", "value": "rock"},
            {"feature": "year", "op": "between", "value": [1990, 1999]},
        ]
    )
    tracks = catalog.tracks_at(np.flatnonzero(m))
    assert tracks and all(t.families == ["rock"] and 1990 <= t.year <= 1999 for t in tracks)
    clean = catalog.filter_mask([{"feature": "explicit", "op": "=", "value": False}])
    assert clean.sum() == catalog.size - 6
    # garbage values are ignored rather than crashing
    assert catalog.filter_mask([{"feature": "energy", "op": ">", "value": "loud"}]).sum() == catalog.size


def test_similarity_prefers_same_style(catalog):
    i = catalog.id_to_idx["t100"]  # Miles Davis
    sims = catalog.similarity(catalog.X[i])
    top = catalog.tracks_at(np.argsort(-sims)[:4])
    assert top[0].id == "t100"
    assert sum(t.families == ["jazz"] for t in top) >= 3


def test_vector_from_features_uses_means_for_missing_dims(catalog):
    v = catalog.vector_from_features({"energy": 0.95})
    assert v is not None and abs(np.linalg.norm(v) - 1) < 1e-5
    assert catalog.vector_from_features({}) is None
