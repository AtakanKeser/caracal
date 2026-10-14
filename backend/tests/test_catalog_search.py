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
