"""Delete what this service may not keep. A dry run unless --yes.

The launch review of 2026-09-12 found four kinds of data here that the terms they came under do not
let this service hold. The code stopped *using* all four on 2026-09-17 — each is quarantined where
it is read — and this script is the second, deliberate half: it removes them.

  video_links     rows the removed yt-dlp scraper wrote (source is not "data_api"): YouTube's
                  Developer Policies III.D, III.E and III.I rule the scraping out
  preview_links   rows Deezer answered: its developer terms allow no commercial use
  track_audio     vectors and measurements taken from store previews: Apple's are "streamed only,
                  and not downloaded, saved, cached", Deezer's allow no derived data. Everything
                  not from a source in caracal.audio.LICENSED_AUDIO goes
  the crawl file  data/raw/add_genres_state.json, 115,450 artist-genre lists fetched with the
                  owner's own Spotify developer credentials: Developer Terms section IV forbids
                  storing them, and the restriction outlives the agreement

Two things it will not do. It will not run for real without an evidence inventory (--inventory):
what existed, how much and from when has to be written down *before* it is gone, and kept outside
the repository, because a deletion that cannot say what it deleted helps nobody. And it does not
touch the catalog: catalog.parquet, search.sqlite, the cards and their vectors still carry the
crawl's genres, and only rebuilding the catalog from other sources ends that.

A deleted row stays in a SQLite file until its pages are rewritten, so the purge ends with a WAL
checkpoint and a VACUUM. Stop the backend first: VACUUM needs the database to itself.

Usage:
  uv run python scripts/purge_unlicensed.py                                  # what would go
  uv run python scripts/purge_unlicensed.py --yes --inventory ~/path/to/inventory.md
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from caracal.audio import LICENSED_AUDIO
from caracal.config import get_settings
from caracal.previews import QUARANTINED

ROOT = Path(__file__).resolve().parents[2]
CRAWL_FILE = ROOT / "data" / "raw" / "add_genres_state.json"
VIDEO_SOURCES_KEPT = ("data_api",)


def targets() -> list[tuple[str, str, str, tuple]]:
    """(table, what these rows are, WHERE clause, parameters) for every kind of row that goes."""
    licensed = sorted(LICENSED_AUDIO)
    if licensed:
        audio_where = f"provider IS NULL OR provider NOT IN ({','.join('?' * len(licensed))})"
    else:
        audio_where = "1 = 1"  # nothing is licensed, so nothing stays
    quarantined = sorted(QUARANTINED)
    return [
        (
            "video_links",
            "matches the yt-dlp scraper wrote",
            f"source IS NULL OR source NOT IN ({','.join('?' * len(VIDEO_SOURCES_KEPT))})",
            VIDEO_SOURCES_KEPT,
        ),
        ("preview_links", "links Deezer answered", f"provider IN ({','.join('?' * len(quarantined))})", tuple(quarantined)),
        ("track_audio", "measurements taken from store previews", audio_where, tuple(licensed)),
    ]


def count(con: sqlite3.Connection, table: str, where: str, params: tuple) -> tuple[int, int]:
    """(rows that go, rows in the table); (0, 0) for a table this database does not have."""
    try:
        going = con.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0]
        total = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return 0, 0
        raise
    return going, total


def database_path(url: str) -> Path:
    if not url.startswith("sqlite:///"):
        raise SystemExit(f"only a SQLite database can be purged by this script, not {url.split(':', 1)[0]}")
    return Path(url.removeprefix("sqlite:///"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--yes", action="store_true", help="delete; without it nothing is touched")
    ap.add_argument("--inventory", type=Path, help="the evidence inventory written before this purge; required with --yes")
    ap.add_argument("--db", type=Path, help="the SQLite file (default: the one the app uses)")
    args = ap.parse_args(argv)

    db = args.db or database_path(get_settings().database_url)
    if not db.exists():
        print(f"no database at {db}", file=sys.stderr)
        return 2

    ro = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    plan = [(t, what, where, params, *count(ro, t, where, params)) for t, what, where, params in targets()]
    ro.close()

    print(f"database: {db}  ({db.stat().st_size / 1e6:,.0f} MB)\n")
    print(f"{'table':15s} {'goes':>10s} {'of':>10s}   what")
    for table, what, _where, _params, going, total in plan:
        print(f"{table:15s} {going:>10,} {total:>10,}   {what}")
    crawl = f"{CRAWL_FILE.stat().st_size / 1e6:.1f} MB" if CRAWL_FILE.exists() else "already gone"
    print(f"{'crawl file':15s} {crawl:>10s} {'':>10s}   {CRAWL_FILE.relative_to(ROOT)}")

    if not args.yes:
        print("\ndry run: nothing was deleted. To delete: --yes --inventory PATH (see the module docstring)")
        return 0

    if args.inventory is None or not args.inventory.expanduser().is_file() or not args.inventory.expanduser().stat().st_size:
        print("\nrefusing: --yes needs --inventory, the evidence inventory written first (and not empty)", file=sys.stderr)
        return 2

    con = sqlite3.connect(db, timeout=5.0)
    try:
        con.execute("BEGIN IMMEDIATE")
        for table, _what, where, params, going, _total in plan:
            if going:
                con.execute(f"DELETE FROM {table} WHERE {where}", params)
        con.commit()
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.execute("VACUUM")
    except sqlite3.OperationalError as exc:
        con.rollback()
        hint = " — stop the backend first, VACUUM needs the database to itself" if "locked" in str(exc) else ""
        print(f"\nnothing was deleted: {exc}{hint}", file=sys.stderr)
        return 1
    finally:
        con.close()

    if CRAWL_FILE.exists():
        CRAWL_FILE.unlink()

    ro = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    left = {t: count(ro, t, where, params)[0] for t, _w, where, params, *_ in plan}
    ro.close()
    print(f"\ndeleted. left to go: {left}; crawl file {'still there' if CRAWL_FILE.exists() else 'gone'}")
    print(f"database is now {db.stat().st_size / 1e6:,.0f} MB. Record this run in the inventory: {args.inventory.expanduser()}")
    return 0 if not any(left.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
