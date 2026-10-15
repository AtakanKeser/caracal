"""caracal.catalog search: punctuation, apostrophes, and the versions the rebuilt catalog keeps apart."""

from __future__ import annotations

import pytest
from conftest import _rows, write_catalog

from caracal import catalog as catalog_mod


def _like(rows: list[dict], artist: str, **changes) -> dict:
    return dict(next(r for r in rows if r["primary_artist"] == artist)) | changes


@pytest.fixture()
def unversioned(tmp_path):
    rows = _rows()
    rows += [
        _like(rows, "Radiohead", id="r-orig", name="You and Whose Army?", popularity=90),
        _like(rows, "Radiohead", id="r-remix", name="You and Whose Army (Fnord remix)", popularity=40),
    ]
    return catalog_mod.Catalog(write_catalog(tmp_path / "unversioned", rows))


@pytest.fixture()
def versioned(tmp_path, monkeypatch):
    # no typo fallback: what is found here, the prefix search found (a little-played record is
    # outside the fallback's most popular 150,000 in the real catalog)
    monkeypatch.setattr(catalog_mod, "FUZZY_CORE", 0)
    rows = [r | {"version": "original"} for r in _rows()]
    rows += [
        _like(rows, "Radiohead", id="r-orig", name="You and Whose Army?", popularity=40),
        _like(rows, "Radiohead", id="r-remix", name="You and Whose Army (Fnord remix)", version="remix", popularity=90),
        _like(rows, "Radiohead", id="r-live", name="You and Whose Army?", version="live", popularity=95),
        _like(rows, "Sezen Aksu", id="s-1", name="Mecnun Leylaya Hasret", popularity=10),
        _like(rows, "Nirvana", id="n-orig", name="Show Me How to Live", popularity=30),
        _like(rows, "Nirvana", id="n-live", name="Show Me How to Live (live in Cuba)", version="live", popularity=80),
        _like(rows, "Tarkan", id="k-1", name="Geceler", popularity=20),
        _like(rows, "Tarkan", id="k-2", name="Haram Geceler", popularity=90),
        _like(rows, "Tarkan", id="k-3", name="Geceler (Akustik)", version="acoustic", popularity=95),
        _like(rows, "Adele", id="a-feat", name="Peaches (feat. Daniel Caesar & Giveon)", popularity=100),
        _like(rows, "Adele", id="a-solo", name="Peaches", popularity=36),
        _like(rows, "Tarkan", id="k-4", name="Bu Şarkılar da Olmasa", popularity=48),
        _like(rows, "Madonna", id="m-fool", name="Fool of Me", popularity=50),
        _like(rows, "Daft Punk", id="d-1", name="Another Night", popularity=10),
        _like(rows, "Daft Punk", id="d-mix", name="Another Night (house mix)", popularity=90),
    ]
    return catalog_mod.Catalog(write_catalog(tmp_path / "versioned", rows))


def test_a_question_mark_does_not_cost_a_title_its_place(unversioned):
    # "army?" used to be a word of its own, so the remix, which says "army", outscored the song; a
    # catalog without versions ranks as before otherwise
    assert unversioned.version is None
    assert unversioned.search("radiohead you and whose army")[0].id == "r-orig"


def test_the_original_comes_first_unless_the_query_asks_for_a_version(versioned):
    assert versioned.search("radiohead you and whose army")[0].id == "r-orig"
    assert versioned.search("radiohead you and whose army live")[0].id == "r-live"
    assert versioned.search("you and whose army remix")[0].id == "r-remix"
    assert versioned.search("you and whose army canlı")[0].id == "r-live"


def test_an_apostrophe_matches_a_title_written_without_it(versioned):
    hits = versioned.search("sezen aksu mecnun leyla'ya hasret")
    assert hits and hits[0].id == "s-1"
    assert versioned.search("mecnun leyla’ya")[0].id == "s-1"


def test_a_title_ending_in_a_version_word_is_still_the_title(versioned):
    assert versioned.search("nirvana show me how to live")[0].id == "n-orig"


def test_a_title_the_query_says_whole_comes_before_one_that_says_more(versioned):
    assert versioned.search("tarkan geceler")[0].id == "k-1"
    # what names a release rather than a take does not count against a title: the song most play
    # comes first; a mix is a take of its own
    assert versioned.search("adele peaches")[0].id == "a-feat"
    assert versioned.search("daft punk another night")[0].id == "d-1"
    # the artist alone names no title: the most popular original comes first, not the shortest title
    assert versioned.search("tarkan")[0].id == "k-2"


def test_a_title_spelled_otherwise_is_found_among_its_artist_s(versioned):
    # the prefix search reads "şarkılarda" as one word, and the typo fallback is off in this fixture
    assert versioned.search("tarkan bu şarkılarda olmasa")[0].id == "k-4"
    assert versioned.search("bu sarkilarda olmasa tarkan")[0].id == "k-4"
    # one shared word is not a title spelled otherwise
    assert versioned.search("madonna make me wanna holler") == []


def test_a_version_is_named_on_screen_unless_the_title_says_it(versioned):
    assert versioned.track_at(versioned.id_to_idx["r-live"]).name == "You and Whose Army? (live)"
    assert versioned.track_at(versioned.id_to_idx["n-live"]).name == "Show Me How to Live (live in Cuba)"
    assert versioned.track_at(versioned.id_to_idx["r-orig"]).name == "You and Whose Army?"


def test_search_ranks_by_listeners_anywhere_and_reads_canli_versiyonu(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog_mod, "FUZZY_CORE", 0)
    rows = [r | {"version": "original", "popularity_global": 10} for r in _rows()]
    rows += [
        # top of its own language, little listened anywhere: a cover nobody named
        _like(rows, "Tarkan", id="cover", name="Bohemian Rhapsody", version="live", popularity=100, popularity_global=40),
        _like(rows, "Queen", id="queen-live", name="Bohemian Rhapsody", version="live", popularity=70, popularity_global=95),
        _like(rows, "Queen", id="queen", name="Bohemian Rhapsody", version="original", popularity=99, popularity_global=99),
    ]
    cat = catalog_mod.Catalog(write_catalog(tmp_path / "global", rows))
    assert cat.search("bohemian rhapsody live")[0].id == "queen-live"
    assert cat.search("bohemian rhapsody canlı versiyonu")[0].id == "queen-live"
    assert cat.search("bohemian rhapsody")[0].id == "queen"
