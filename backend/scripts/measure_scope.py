"""How the rebuilt catalog's scope rule treats each language and the sample's strata.

scripts/build_mb_catalog.py keeps the canonical recordings ListenBrainz counts at least MIN_LISTENERS
listeners for. ListenBrainz's listeners are not the world's, so a single threshold may keep far fewer
of one language's songs than of another's; the owner's rule is that every language is played alike.
This reads the counts and each canonical recording's release language and reports, per threshold:

  languages   how many recordings each language keeps
  strata      how many of the open-sources sample's certain matches would be in (the region tags
              Turkish, Latin, German and Japanese above all)

and the same under a per-language floor: a language keeps at least its FLOOR most listened songs
with any listeners, whatever the threshold.

Writes data/probe/scope/report.md.

Usage: uv run python scripts/measure_scope.py
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from build_mb_catalog import Sources, read_popularity, recording_languages

from caracal.mbdata import FACTS

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = DATA / "probe" / "scope"
THRESHOLDS = (1, 3, 10, 25, 50, 100, 200)
FLOORS = (5000, 20000)
SHOWN = ("eng", "spa", "deu", "fra", "jpn", "por", "ita", "tur", "rus", "kor", "zho", "hin", "")


def pct(x: float) -> str:
    return f"{100 * x:.1f}%" if x == x else "—"


def with_floor(df: pd.DataFrame, threshold: int, floor: int) -> pd.Series:
    """In scope: at least `threshold` listeners, or among the language's `floor` most listened."""
    rank = df.sort_values("listeners", ascending=False, kind="stable").groupby("language").cumcount()
    return (df["listeners"] >= threshold) | (rank.reindex(df.index) < floor)


def main() -> int:
    pop = read_popularity(Sources().popularity)
    pop = pop.drop_duplicates("recording_mbid")
    df = pop.assign(language=recording_languages(pd.Index(pop["recording_mbid"]), FACTS).to_numpy())
    lines = [
        f"recordings with listens: {len(df):,} (of the {Sources().dump.name} canonical recordings asked so far)",
        "",
        "| listeners at least | records | " + " | ".join(code or "none" for code in SHOWN) + " |",
        "|---:|---:|" + "---:|" * len(SHOWN),
    ]
    for t in THRESHOLDS:
        kept = df[df["listeners"] >= t]
        counts = Counter(kept["language"])
        lines.append(f"| {t} | {len(kept):,} | " + " | ".join(f"{counts.get(c, 0):,}" for c in SHOWN) + " |")
    floor_pool = df[df["listeners"] >= 2]  # the floor is drawn from recordings with at least two listeners
    for t in THRESHOLDS[3:]:
        for floor in FLOORS:
            kept = df[(df["listeners"] >= t) | df.index.isin(floor_pool.index[with_floor(floor_pool, 10**9, floor)])]
            counts = Counter(kept["language"])
            lines.append(f"| {t}, floor {floor:,} | {len(kept):,} | " + " | ".join(f"{counts.get(c, 0):,}" for c in SHOWN) + " |")

    m = pd.read_csv(DATA / "probe" / "matching" / "matches.csv", dtype=str).fillna("")
    m = m[m["certain"] == "True"]
    sample = pd.read_csv(DATA / "probe" / "open-sources" / "sample.csv").set_index("id")
    s = m[m["track_id"].isin(sample.index)].copy()
    s["stratum"] = s["track_id"].map(sample["stratum"])
    listeners = df.set_index("recording_mbid")["listeners"]
    s["listeners"] = s["recording_mbid"].map(listeners).fillna(0)
    floored = set(floor_pool.loc[with_floor(floor_pool, 10**9, FLOORS[-1]), "recording_mbid"])
    s["floored"] = s["recording_mbid"].isin(floored)
    lines += [
        "",
        "## The sample's certain matches in scope",
        "",
        f"| stratum | n | any listens | at least 50 | at least 100 | 100, floor {FLOORS[-1]:,} |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, g in [("ALL", s), *s.groupby("stratum")]:
        lines.append(
            f"| {name} | {len(g)} | {pct((g['listeners'] > 0).mean())} | {pct((g['listeners'] >= 50).mean())} "
            f"| {pct((g['listeners'] >= 100).mean())} | {pct(((g['listeners'] >= 100) | g['floored']).mean())} |"
        )
    OUT.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines)
    (OUT / "report.md").write_text(text + "\n")
    print(text)
    print(f"\nlisteners: median {np.median(df['listeners']):.0f}, 90th {np.percentile(df['listeners'], 90):.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
