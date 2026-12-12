"""scripts/migrate_history.py: the history moved to the rebuilt catalog's ids, in a copy."""

from __future__ import annotations

import json
import sqlite3

import migrate_history as mh
from sqlalchemy import create_engine

from caracal import db as db_mod

REMAP = {"old-boh": "mb-boh", "old-tutti": "mb-tutti-live"}
T = "2026-10-09 12:00:00.000000"


def _live(tmp_path):
    path = tmp_path / "live.sqlite3"
    db_mod.Base.metadata.create_all(create_engine(f"sqlite:///{path}"))
    with sqlite3.connect(path) as conn:
        onboarding = {"families": ["rock"], "seed_track_ids": ["old-boh", "old-gone"]}
        conn.execute(
            "INSERT INTO profiles (id, name, created_at, plan, llm_used, onboarding, held, active_seeds, active_text) "
            f"VALUES (?, ?, '{T}', 'free', 0, ?, ?, ?, ?)",
            (
                "p1",
                "Ada",
                json.dumps(onboarding),
                json.dumps({"track_ids": ["old-tutti"], "note": "later"}),
                json.dumps(["old-gone"]),
                json.dumps({"query": "x", "ids": ["old-boh", "old-gone"], "scores": [0.9, 0.8]}),
            ),
        )
        for i, track in enumerate(["old-boh", "old-gone", "old-tutti"], start=1):
            conn.execute(
                "INSERT INTO recommendations (id, profile_id, queue_id, position, track_id, source, explore, created_at) "
                f"VALUES (?, 'p1', 'q', ?, ?, 'queue', 0, '{T}')",
                (i, i, track),
            )
            conn.execute(f"INSERT INTO plays (profile_id, track_id, started_at) VALUES ('p1', ?, '{T}')", (track,))
        links = [  # track, video, source, unavailable, resolved
            ("old-boh", "v-boh", "data_api", 0, "2026-10-01"),
            ("old-tutti", "v-scraped", "ytdlp", 0, "2026-10-01"),  # from a removed back-end: never served
            ("old-gone", "v-gone", "data_api", 0, "2026-10-01"),  # its song has no record
        ]
        for track, video, source, unavailable, resolved in links:
            conn.execute(
                "INSERT INTO video_links (track_id, video_id, source, unavailable, resolved_at, bad_video_ids) VALUES (?, ?, ?, ?, ?, '[]')",
                (track, video, source, unavailable, resolved),
            )
        for track, provider in (("old-boh", "itunes"), ("old-tutti", "deezer")):
            conn.execute(
                "INSERT INTO preview_links (track_id, country, provider, unavailable, resolved_at) VALUES (?, 'us', ?, 0, ?)",
                (track, provider, T),
            )
        for track, kind, rec in (("old-boh", "like", 1), ("old-gone", "skip", 2)):
            conn.execute(
                "INSERT INTO feedback (profile_id, track_id, kind, recommendation_id, created_at) VALUES ('p1', ?, ?, ?, ?)",
                (track, kind, rec, T),
            )
    return path


def test_the_copy_is_rewritten_and_the_live_database_is_not(tmp_path):
    live = _live(tmp_path)
    before = live.read_bytes()
    copy = tmp_path / "mb" / "caracal.sqlite3"
    mh.copy_database(live, copy)
    report = mh.migrate(copy, REMAP)
    assert live.read_bytes() == before
    assert report["plays"] == {"rows": 3, "moved": 2, "kept_aside": 1}
    assert report["feedback"] == {"rows": 2, "moved": 1, "kept_aside": 1}
    with sqlite3.connect(copy) as conn:
        assert sorted(r[0] for r in conn.execute("SELECT track_id FROM plays")) == ["mb-boh", "mb-tutti-live"]
        assert [r[0] for r in conn.execute("SELECT track_id FROM legacy_plays")] == ["old-gone"]
        # the like still points at its recommendation; nothing points at one kept aside
        assert conn.execute("SELECT recommendation_id FROM feedback").fetchall() == [(1,)]
        onboarding, held, seeds = conn.execute("SELECT onboarding, held, active_seeds FROM profiles").fetchone()
    assert json.loads(onboarding) == {"families": ["rock"], "seed_track_ids": ["mb-boh"]}
    assert json.loads(held) == {"track_ids": ["mb-tutti-live"], "note": "later"}
    assert json.loads(seeds) == []
    assert report["profiles"] == {"profiles": 1, "ids_moved": 2, "ids_left_out": 2, "text_results_emptied": 1}
    assert report["links"] == {"video_links": 1, "preview_links": 1}
    with sqlite3.connect(copy) as conn:
        assert conn.execute("SELECT video_id FROM video_links WHERE track_id = 'mb-boh'").fetchone() == ("v-boh",)
        assert conn.execute("SELECT COUNT(*) FROM video_links WHERE track_id = 'mb-tutti-live'").fetchone() == (0,)
        assert conn.execute("SELECT provider FROM preview_links WHERE track_id = 'mb-boh'").fetchone() == ("itunes",)
