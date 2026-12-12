"""scripts/purge_unlicensed.py: dry by default, refuses without an inventory, deletes only what may not stay."""

from __future__ import annotations

import sqlite3

import purge_unlicensed as purge
import pytest

from caracal import db as db_mod
from caracal.db import PreviewLink, TrackAudio, VideoLink, utcnow


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """A database with one row of every kind, and a stand-in for the crawl file."""
    path = tmp_path / "purge.sqlite3"
    db_mod.reset_engine_for_tests(f"sqlite:///{path}")
    with db_mod._SessionLocal() as s:
        for tid, source in (("v1", "ytdlp"), ("v2", None), ("v3", "data_api")):
            s.add(VideoLink(track_id=tid, video_id="x", source=source, resolved_at=utcnow(), bad_video_ids=[]))
        for tid, provider in (("p1", "deezer"), ("p2", "itunes"), ("p3", None)):
            s.add(
                PreviewLink(
                    track_id=tid, country="tr", provider=provider, preview_url="u", resolved_at=utcnow(), unavailable=False
                )
            )
        for tid, provider in (("a1", "deezer"), ("a2", "itunes"), ("a3", None), ("a4", "a-licensed-source")):
            s.add(TrackAudio(track_id=tid, pipeline="p", provider=provider, embedding=b"\x00\x01", ok=True))
        s.commit()
    db_mod._engine.dispose()  # VACUUM wants the file to itself
    crawl = tmp_path / "add_genres_state.json"
    crawl.write_text("{}")
    monkeypatch.setattr(purge, "CRAWL_FILE", crawl)
    monkeypatch.setattr(purge, "ROOT", tmp_path)
    return path, crawl


def _ids(path, table: str) -> set[str]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {r[0] for r in con.execute(f"SELECT track_id FROM {table}")}
    finally:
        con.close()


def test_it_is_a_dry_run_unless_told_otherwise(world, capsys):
    path, crawl = world
    assert purge.main(["--db", str(path)]) == 0
    assert "dry run: nothing was deleted" in capsys.readouterr().out
    assert _ids(path, "video_links") == {"v1", "v2", "v3"} and _ids(path, "track_audio") == {"a1", "a2", "a3", "a4"}
    assert crawl.exists()


def test_it_refuses_to_delete_without_an_inventory_written_first(world, tmp_path, capsys):
    path, crawl = world
    empty = tmp_path / "empty.md"
    empty.write_text("")
    for extra in ([], ["--inventory", str(tmp_path / "missing.md")], ["--inventory", str(empty)]):
        assert purge.main(["--db", str(path), "--yes", *extra]) == 2
    assert "needs --inventory" in capsys.readouterr().err
    assert _ids(path, "preview_links") == {"p1", "p2", "p3"} and crawl.exists()


def test_it_deletes_only_what_may_not_stay(world, tmp_path):
    path, crawl = world
    inventory = tmp_path / "inventory.md"
    inventory.write_text("# what existed before the purge\n")
    assert purge.main(["--db", str(path), "--yes", "--inventory", str(inventory)]) == 0
    assert _ids(path, "video_links") == {"v3"}  # the Data API's own match stays
    assert _ids(path, "preview_links") == {"p2", "p3"}  # iTunes' stay; so does the old unlabelled row
    assert _ids(path, "track_audio") == set()  # nothing is licensed, so nothing stays
    assert not crawl.exists()
    assert purge.main(["--db", str(path), "--yes", "--inventory", str(inventory)]) == 0  # and it is safe to run twice


def test_a_licensed_source_survives_the_purge(world, tmp_path, monkeypatch):
    path, _crawl = world
    inventory = tmp_path / "inventory.md"
    inventory.write_text("x")
    monkeypatch.setattr(purge, "LICENSED_AUDIO", frozenset({"a-licensed-source"}))
    assert purge.main(["--db", str(path), "--yes", "--inventory", str(inventory)]) == 0
    assert _ids(path, "track_audio") == {"a4"}
