"""Move the listeners' history onto the rebuilt catalog's ids, in a copy of the database.

scripts/build_mb_catalog.py writes data/mb/id_remap.parquet: every song the matcher found with
certainty, its old track id beside the record it became. This takes a consistent copy of the live
database (SQLite's backup API, so a running app's write-ahead log comes along) and rewrites the copy:

  feedback, plays, recommendations   track_id to the new id; a row whose song has no certain record
                                     moves to legacy_<table> in the same copy, kept for review, not
                                     dropped (docs/roadmap.md: an uncertain match is never approved
                                     automatically)
  profiles                           the ids held in onboarding seeds, the held set, the active seeds
                                     and picks; an id without a record is left out. The active text
                                     result is emptied: its ids and scores are parallel lists over
                                     the old catalog, and the next request computes it again

  video_links, preview_links          copied to the new id where they may still be served: a YouTube
                                     video the Data API found (not the removed scraper's rows, not
                                     "nothing found", which the new title should search again) and
                                     an iTunes preview (not the quarantined Deezer ones); where several
                                     old songs became one record, the most recently resolved wins

The other caches keyed by the old ids (cards, genre labels, audio, facts, intents) are left as they
are: each is rebuilt or purged on its own. The live database is opened read-only and never written.

Usage: uv run python scripts/migrate_history.py [--db data/caracal.sqlite3] [--out data/mb/caracal.sqlite3]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
EVENTS = ("feedback", "plays", "recommendations")
# profile columns that hold track ids, and where inside each one they sit
PROFILE_IDS = {
    "onboarding": ("seed_track_ids",),
    "held": ("track_ids",),
    "active_seeds": (),  # a list of ids
    "active_picks": (),
}


def copy_database(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as source, sqlite3.connect(dst) as target:
        source.backup(target)


def _remap_ids(value, keys: tuple[str, ...], remap: dict[str, str]):
    """The same JSON value with its ids moved to the new ones; ids without one are left out."""
    if value is None:
        return None, 0, 0
    if not keys:
        ids = list(value) if isinstance(value, list) else []
        kept = [remap[i] for i in ids if i in remap]
        return kept, len(kept), len(ids) - len(kept)
    if not isinstance(value, dict):
        return value, 0, 0
    out, moved, lost = dict(value), 0, 0
    for key in keys:
        ids = value.get(key)
        if isinstance(ids, list):
            kept = [remap[i] for i in ids if i in remap]
            out[key] = kept
            moved, lost = moved + len(kept), lost + len(ids) - len(kept)
    return out, moved, lost


def migrate(db: Path, remap: dict[str, str]) -> dict:
    """Rewrite the copy at `db` in place; returns what moved and what did not."""
    report: dict = {}
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TEMP TABLE remap (old TEXT PRIMARY KEY, new TEXT NOT NULL)")
        conn.executemany("INSERT INTO remap VALUES (?, ?)", remap.items())
        for table in EVENTS:
            total = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            conn.execute(f"DROP TABLE IF EXISTS legacy_{table}")
            conn.execute(f"CREATE TABLE legacy_{table} AS SELECT * FROM {table} WHERE track_id NOT IN (SELECT old FROM remap)")
            lost = conn.execute(f"DELETE FROM {table} WHERE track_id NOT IN (SELECT old FROM remap)").rowcount
            conn.execute(f"UPDATE {table} SET track_id = (SELECT new FROM remap WHERE old = {table}.track_id)")
            report[table] = {"rows": total, "moved": total - lost, "kept_aside": lost}
        # a judgement of a recommendation kept aside no longer points at it
        conn.execute(
            "UPDATE feedback SET recommendation_id = NULL WHERE recommendation_id IN (SELECT id FROM legacy_recommendations)"
        )
        profiles = {"profiles": 0, "ids_moved": 0, "ids_left_out": 0}
        profiles["text_results_emptied"] = conn.execute(
            "UPDATE profiles SET active_text = NULL WHERE active_text IS NOT NULL"
        ).rowcount
        cols = [c for c in PROFILE_IDS if c in {r[1] for r in conn.execute("PRAGMA table_info(profiles)")}]
        for row in conn.execute(f"SELECT id, {', '.join(cols)} FROM profiles").fetchall():
            updates = {}
            for col, raw in zip(cols, row[1:], strict=True):
                if raw is None:
                    continue
                value, moved, lost = _remap_ids(json.loads(raw), PROFILE_IDS[col], remap)
                updates[col] = json.dumps(value)
                profiles["ids_moved"] += moved
                profiles["ids_left_out"] += lost
            if updates:
                profiles["profiles"] += 1
                conn.execute(
                    f"UPDATE profiles SET {', '.join(f'{c} = ?' for c in updates)} WHERE id = ?", [*updates.values(), row[0]]
                )
        report["profiles"] = profiles
        report["links"] = {
            "video_links": conn.execute(
                "INSERT OR IGNORE INTO video_links "
                "(track_id, video_id, title, source, duration_s, resolved_at, unavailable, bad_video_ids) "
                "SELECT r.new, v.video_id, v.title, v.source, v.duration_s, v.resolved_at, v.unavailable, v.bad_video_ids "
                "FROM video_links v JOIN remap r ON r.old = v.track_id "
                "WHERE v.source = 'data_api' AND NOT v.unavailable AND v.video_id IS NOT NULL ORDER BY v.resolved_at DESC"
            ).rowcount,
            "preview_links": conn.execute(
                "INSERT OR IGNORE INTO preview_links (track_id, country, provider, apple_track_id, preview_url, artwork_url, "
                "apple_url, link_url, title, duration_s, resolved_at, unavailable) "
                "SELECT r.new, p.country, p.provider, p.apple_track_id, p.preview_url, p.artwork_url, p.apple_url, p.link_url, "
                "p.title, p.duration_s, p.resolved_at, p.unavailable "
                "FROM preview_links p JOIN remap r ON r.old = p.track_id "
                "WHERE p.provider = 'itunes' AND NOT p.unavailable ORDER BY p.resolved_at DESC"
            ).rowcount,
        }
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", type=Path, default=DATA / "caracal.sqlite3")
    ap.add_argument("--remap", type=Path, default=DATA / "mb" / "id_remap.parquet")
    ap.add_argument("--out", type=Path, default=DATA / "mb" / "caracal.sqlite3")
    args = ap.parse_args()
    if args.out.resolve() == args.db.resolve():
        raise SystemExit("the copy may not be the live database")
    r = pd.read_parquet(args.remap)
    remap = dict(zip(r.loc[r["in_catalog"], "track_id"], r.loc[r["in_catalog"], "id"], strict=True))
    copy_database(args.db, args.out)
    report = migrate(args.out, remap)
    (args.out.with_suffix(".migration.json")).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
