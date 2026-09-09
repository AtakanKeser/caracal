"""Compare two models' knowledge cards on the same songs: which one to spend the catalog's budget on.

Quality here is not "does the card read well". It is three measurable things: does the model know the
songs listeners ask about, does it admit when it does not, and do the two agree on facts that have
one answer (the language of the lyrics). Retrieval quality is measured separately by eval_cards.py,
which is the number that actually decides.

Usage: uv run --directory backend python scripts/compare_cards.py gpt-5.4-nano gpt-5-nano
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd
import yaml
from sqlalchemy import select

from caracal.catalog import fold
from caracal.db import TrackCard, get_session

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
SUITE = Path(__file__).resolve().parents[1] / "evals" / "asks.yaml"


def cards_of(session, model: str) -> pd.DataFrame:
    rows = session.execute(select(TrackCard).where(TrackCard.model == model)).scalars().all()
    return pd.DataFrame(
        [
            {
                "track_id": r.track_id,
                "language": (r.language or "Unknown").strip().title(),
                "themes": r.themes or [],
                "occasions": r.occasions or [],
                "confidence": r.confidence,
                "summary": r.summary or "",
            }
            for r in rows
        ]
    ).set_index("track_id")


def suite_ids(df: pd.DataFrame) -> set[str]:
    scenarios = yaml.safe_load(SUITE.read_text())
    wants = [w for s in scenarios for w in s.get("expect", {}).get("queue", {}).get("any_of_tracks", [])]
    names, artists = df["name"].map(fold), df["primary_artist"].map(fold)
    ids: set[str] = set()
    for want in wants:
        name, _, artist = want.partition("|")
        mask = names.str.contains(fold(name), regex=False)
        if artist:
            mask &= artists.str.contains(fold(artist), regex=False)
        ids |= set(df.loc[mask, "id"])
    return ids


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs=2)
    ap.add_argument("--show", type=int, default=4)
    args = ap.parse_args()

    cat = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "name", "primary_artist", "popularity"])
    session = next(get_session())
    a, b = (cards_of(session, m) for m in args.models)
    shared = sorted(set(a.index) & set(b.index))
    if not shared:
        print("the two models have no songs in common")
        return 1
    famous = suite_ids(cat)
    names = cat.set_index("id")
    print(f"{len(shared):,} songs carded by both; {len(set(shared) & famous)} of them the ask suite expects to see\n")

    print("| measure | " + " | ".join(args.models) + " |\n|---|---|---|")
    rows: list[tuple[str, list[str]]] = []
    groups = {"asked about by the suite": set(shared) & famous, "little-known": set(shared) - famous}
    for label, ids in groups.items():
        ids = sorted(ids)
        if not ids:
            continue
        for level in ("high", "medium", "low"):
            rows.append(
                (
                    f"{label}: {level} confidence",
                    [f"{(df.loc[ids, 'confidence'] == level).mean():.0%}" for df in (a, b)],
                )
            )
        rows.append((f"{label}: has themes", [f"{(df.loc[ids, 'themes'].map(len) > 0).mean():.0%}" for df in (a, b)]))
    guessing = [
        f"{((df.loc[shared, 'confidence'] == 'low') & (df.loc[shared, 'themes'].map(len) > 0)).mean():.0%}" for df in (a, b)
    ]
    rows.append(("themes written while admitting a guess", guessing))
    rows.append(("language Unknown", [f"{(df.loc[shared, 'language'] == 'Unknown').mean():.0%}" for df in (a, b)]))
    rows.append(("summary written", [f"{(df.loc[shared, 'summary'].str.len() > 10).mean():.0%}" for df in (a, b)]))
    for label, cells in rows:
        print(f"| {label} | {' | '.join(cells)} |")

    agree = (a.loc[shared, "language"] == b.loc[shared, "language"]).mean()
    overlap = []
    for t in shared:
        ta = {x.lower() for x in a.loc[t, "themes"]}
        tb = {x.lower() for x in b.loc[t, "themes"]}
        if ta or tb:  # both leaving a song blank is agreement, not a disagreement to average in
            overlap.append(len(ta & tb) / len(ta | tb))
    written = f"{sum(overlap) / max(len(overlap), 1):.0%} on the {len(overlap)} songs either wrote themes for"
    print(f"\nthey agree on the language of {agree:.0%} of the songs; themes overlap {written}")

    print("\nside by side:")
    for tid in sorted(set(shared) & famous, key=lambda t: -names.loc[t, "popularity"])[: args.show]:
        print(f"\n  {names.loc[tid, 'name'][:40]} — {names.loc[tid, 'primary_artist'][:22]}")
        for model, df in zip(args.models, (a, b), strict=True):
            r = df.loc[tid]
            themes = json.dumps(r["themes"], ensure_ascii=False)[:58]
            occasions = json.dumps(r["occasions"], ensure_ascii=False)[:42]
            print(f"    {model:<14} {r['confidence']:<7} {r['language']:<12} {themes} {occasions}")
            print(f"    {'':<14} {r['summary'][:100]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
