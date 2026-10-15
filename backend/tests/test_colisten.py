"""Co-listening: the rebuilt catalog's stand-in for audio similarity (caracal.catalog.Catalog.colisten)."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
from conftest import _rows, write_catalog

from caracal import catalog as catalog_mod
from caracal.recommender import TasteProfile, build_queue

EDGES = [  # artist, neighbour, ListenBrainz's score; Miles Davis sounds nothing like Queen in the fixture
    ("m-queen", "m-miles-davis", 10),
    ("m-queen", "m-madonna", 5),
    ("m-madonna", "m-abba", 3),
]


def _linked_dir(tmp_path, audio: bool = True):
    rows = _rows()
    for r in rows:
        r["artist_mbids"] = "m-" + r["primary_artist"].lower().replace(" ", "-")
        r["popularity"] = 50
    d = write_catalog(tmp_path / f"linked-{audio}", rows)
    pd.DataFrame(EDGES, columns=["artist_mbid", "neighbour_mbid", "score"]).to_parquet(d / "artist_neighbours.parquet")
    if not audio:  # as the rebuilt catalog is (test_catalog_without_features.py)
        (d / "features.npy").unlink()
        meta = json.loads((d / "catalog_meta.json").read_text())
        for key in ("similarity_features", "feature_means", "feature_stds"):
            meta.pop(key)
        (d / "catalog_meta.json").write_text(json.dumps(meta))
    return d


@pytest.fixture()
def linked(tmp_path):
    return catalog_mod.Catalog(_linked_dir(tmp_path))


def _code(cat, artist: str) -> int:
    return int(cat.artist_codes[np.flatnonzero(cat.df["primary_artist"].to_numpy() == artist)[0]])


def _by(cat, values: np.ndarray, artist: str) -> float:
    return float(values[cat.df["primary_artist"].to_numpy() == artist].max())


def test_an_artist_s_neighbours_are_lifted_by_how_close_they_are(linked):
    near = linked.colisten({_code(linked, "Queen"): 1.0})
    assert _by(linked, near, "Miles Davis") == 1.0 and _by(linked, near, "Madonna") == 0.5
    assert _by(linked, near, "ABBA") == 0.0  # a neighbour's neighbour is not a neighbour
    assert _by(linked, near, "Queen") == 0.0  # the artist itself is the artist term's business


def test_a_disliked_artist_lifts_nobody_and_a_catalog_without_edges_says_nothing(linked, catalog):
    assert linked.colisten({_code(linked, "Queen"): -1.0}) is None
    assert catalog.neighbours is None and catalog.colisten({0: 1.0}) is None


def test_a_listener_who_likes_queen_is_offered_miles_davis_first(linked):
    tp = TasteProfile(artist_affinity={_code(linked, "Queen"): 1.0})
    first = [r.track.primary_artist for r in build_queue(linked, tp, size=3, seed=0).items]
    assert "Miles Davis" in first[:2]


def test_a_request_naming_a_song_lifts_its_artist_s_neighbours(tmp_path):
    # without audio, as in the rebuilt catalog: "Queen gibi" answers with whom Queen's listeners play,
    # ahead of the rest of rock, which the named song's family lifts too
    unheard = catalog_mod.Catalog(_linked_dir(tmp_path, audio=False))
    queen = np.flatnonzero(unheard.df["primary_artist"].to_numpy() == "Queen")[:1]
    q = build_queue(unheard, TasteProfile(), size=4, seed=0, seed_rows=queen)
    assert [r.track.primary_artist for r in q.items][:2] == ["Queen", "Miles Davis"]


def test_a_queue_fills_when_one_artist_holds_the_top_and_nothing_has_audio(tmp_path):
    """The rebuilt catalog keeps every version of a song and has no audio: a listener who likes one
    artist found that artist's records taking every early candidate, and the share cap on songs
    without audio held the queue to two."""
    rows = _rows()
    queen = next(r for r in rows if r["primary_artist"] == "Queen")
    rows += [dict(queen, id=f"q{k}", name=f"Queen take {k}", popularity=99) for k in range(120)]
    for r in rows:
        r["artist_mbids"] = "m-" + r["primary_artist"].lower().replace(" ", "-")
    d = write_catalog(tmp_path / "many", rows)
    (d / "features.npy").unlink()
    meta = json.loads((d / "catalog_meta.json").read_text())
    for key in ("similarity_features", "feature_means", "feature_stds"):
        meta.pop(key)
    (d / "catalog_meta.json").write_text(json.dumps(meta))
    cat = catalog_mod.Catalog(d)
    tp = TasteProfile(artist_affinity={_code(cat, "Queen"): 1.0})
    q = build_queue(cat, tp, size=8, seed=0)
    assert len(q.items) == 8 and len({r.track.primary_artist for r in q.items}) == 8


SONG_EDGES = [  # record, neighbour, ListenBrainz's score: Queen's anthem is played with Tarkan's
    ("t000", "t130", 20),
    ("t000", "t100", 10),
]


def _songs_dir(tmp_path, artists: bool = True):
    d = _linked_dir(tmp_path, audio=False)
    pd.DataFrame(SONG_EDGES, columns=["id", "neighbour_id", "score"]).to_parquet(d / "recording_neighbours.parquet")
    if not artists:  # only the songs' edges: what they lift, no artist edge lifts too
        (d / "artist_neighbours.parquet").unlink()
    return d


def test_a_song_s_session_neighbours_are_lifted_by_how_close_they_are(tmp_path):
    cat = catalog_mod.Catalog(_songs_dir(tmp_path))
    near = cat.similar_songs({cat.id_to_idx["t000"]: 1.0})
    assert near[cat.id_to_idx["t130"]] == 1.0 and near[cat.id_to_idx["t100"]] == 0.5
    assert near[cat.id_to_idx["t001"]] == 0.0  # Queen's other songs: the artist term's business
    assert cat.similar_songs({cat.id_to_idx["t130"]: 1.0}) is None  # a song with no edges of its own


def test_a_listener_who_liked_a_song_hears_what_is_played_with_it_and_is_not_cold(tmp_path):
    cat = catalog_mod.Catalog(_songs_dir(tmp_path))
    tp = TasteProfile(song_weights={cat.id_to_idx["t000"]: 1.0})
    assert not tp.is_cold  # no audio, so no taste vector, but a liked song is a listener known
    first = [r.track.id for r in build_queue(cat, tp, size=3, seed=0).items]
    assert "t130" in first[:2]


def test_a_request_naming_a_song_lifts_what_is_played_with_it_and_keeps_it_first(tmp_path):
    cat = catalog_mod.Catalog(_songs_dir(tmp_path, artists=False))
    q = build_queue(cat, TasteProfile(), size=4, seed=0, seed_rows=np.array([cat.id_to_idx["t000"]]))
    assert [r.track.id for r in q.items][:2] == ["t000", "t130"]
    # with the artist edges as well, the named song still comes first
    both = catalog_mod.Catalog(_songs_dir(tmp_path / "both"))
    q = build_queue(both, TasteProfile(), size=4, seed=0, seed_rows=np.array([both.id_to_idx["t000"]]))
    assert [r.track.id for r in q.items][0] == "t000"
