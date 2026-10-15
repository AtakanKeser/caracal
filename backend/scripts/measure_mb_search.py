"""The app's own search on the rebuilt catalog, for the songs our listeners know.

A listener finds a song by typing its artist and its title. For every song of the history the
rebuilt catalog holds (data/mb/id_remap.parquet), this asks caracal.catalog.Catalog.search the same
query of both catalogs, the song's artist and its title as the matcher cleans it (no "(feat. X)" or
"- 2011 Remaster", which no one types), and counts how often the song's record comes first and how
often it is among the first ten. The old catalog's count is the bar: there the record is the
history's own id. Where another record comes first, it is counted apart when it is another version
of the same song, or a record of another canonical group with the same artist, title and version
(MusicBrainz keeps "Queen" and "Queen & David Bowie" apart).

Writes data/probe/mb-catalog/search.md.

Usage: uv run python scripts/measure_mb_search.py [--mb data/mb] [--limit N]
"""

from __future__ import annotations

import argparse
import re
import time
from pathlib import Path

import pandas as pd

from caracal.catalog import Catalog, fold
from caracal.matching import clean_title

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = DATA / "probe" / "mb-catalog"
TOP = 10


def rank(catalog, query: str, wanted: str, top: int = TOP) -> tuple[int, str]:
    """1-based place of `wanted` among the first `top` results (0 if absent), and the first result."""
    ids = [t.id for t in catalog.search(query, top)]
    return (ids.index(wanted) + 1 if wanted in ids else 0), (ids[0] if ids else "")


def same_name(df: pd.DataFrame) -> pd.Series:
    """Folded artist (a leading "the" aside), title and version: one key for records a listener
    cannot tell apart."""
    words = lambda s: s.map(lambda t: " ".join(re.findall(r"\w+", fold(t))))  # noqa: E731
    return words(df["primary_artist"]).str.replace(r"^the ", "", regex=True) + "|" + words(df["name"]) + "|" + df["version"]


def pct(x: float) -> str:
    return f"{100 * x:.1f}%" if x == x else "—"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mb", type=Path, default=DATA / "mb")
    ap.add_argument("--limit", type=int, default=0, help="search this many songs, drawn at random (0: all)")
    args = ap.parse_args()

    t0 = time.time()
    remap = pd.read_parquet(args.mb / "id_remap.parquet")
    remap = remap[remap["in_catalog"]].drop_duplicates("track_id")
    old, new = Catalog(DATA), Catalog(args.mb)
    print(f"catalogs loaded in {time.time() - t0:.0f}s", flush=True)
    remap = remap[remap["track_id"].isin(old.id_to_idx)]
    if args.limit and len(remap) > args.limit:
        remap = remap.sample(args.limit, random_state=0)
    group_of = dict(zip(new.df["id"], new.df["canonical_mbid"], strict=True))
    name_of = dict(zip(new.df["id"], same_name(new.df), strict=True))

    rows = []
    for r in remap.itertuples():
        song = old.df.iloc[old.id_to_idx[r.track_id]]
        query = f"{song['primary_artist']} {clean_title(song['name'])}"
        old_place, _ = rank(old, query, r.track_id)
        new_place, first = rank(new, query, r.id)
        rows.append(
            {
                "query": query,
                "old": old_place,
                "new": new_place,
                "new_first": first,
                "same_song_first": new_place != 1 and group_of.get(first) == r.canonical,
                "same_name_first": new_place != 1 and group_of.get(first) != r.canonical and name_of.get(first) == name_of[r.id],
            }
        )
    df = pd.DataFrame(rows)
    misses = df[(df["new"] != 1) & ~df["same_song_first"] & ~df["same_name_first"]]
    names = new.df.set_index("id")[["primary_artist", "name", "version"]]
    lines = [
        f"songs searched: {len(df):,} (history songs the rebuilt catalog holds), {time.time() - t0:.0f}s",
        "",
        "| | old catalog | rebuilt catalog |",
        "|---|---:|---:|",
        f"| the song first | {pct((df['old'] == 1).mean())} | {pct((df['new'] == 1).mean())} |",
        f"| among the first {TOP} | {pct((df['old'] > 0).mean())} | {pct((df['new'] > 0).mean())} |",
        f"| another version of it first | — | {pct(df['same_song_first'].mean())} |",
        f"| a namesake from another group first | — | {pct(df['same_name_first'].mean())} |",
        f"| something else first | {pct((df['old'] != 1).mean())} | {pct(len(misses) / max(len(df), 1))} |",
        "",
        "## Something else first, in the rebuilt catalog (first 25)",
        "",
        "| query | place | first result |",
        "|---|---:|---|",
    ]
    for r in misses.head(25).itertuples():
        f = names.loc[r.new_first] if r.new_first in names.index else None
        shown = f"{f['primary_artist']} — {f['name']} [{f['version']}]" if f is not None else "(nothing)"
        lines.append(f"| {r.query} | {r.new or '—'} | {shown} |")
    OUT.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines)
    (OUT / "search.md").write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
