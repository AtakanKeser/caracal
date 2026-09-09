"""Pull what people are listening to right now into data/raw/new_releases.json.

The datasets behind the catalog stop in 2021 because Spotify closed the audio-features endpoints in
November 2024, so nothing newer can be had with the nine features attached. Current music has to
come from the stores instead: Apple publishes a most-played feed per country, and its lookup API
fills in release date, genre, duration and a preview URL. Popularity is derived from the chart
position, which is the only popularity signal a store hands out.

The file accumulates across runs. A song that drops off every chart stays in it, its popularity
fading a little each week from the peak it reached, so a rebuild never silently loses the music
people were listening to last month.

These rows arrive without audio features. build_catalog.py keeps them anyway and marks them
`has_features = false`: they are reachable by name, genre and year, they just cannot take part in
audio similarity until something computes features from the preview.

Usage: uv run --directory backend python scripts/fetch_new_releases.py [--limit 100]
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"

RSS = "https://rss.marketingtools.apple.com/api/v2/{country}/music/most-played/{limit}/songs.json"
LOOKUP = "https://itunes.apple.com/lookup"

# markets worth carrying: the big catalogues plus the languages the region tagger knows about
COUNTRIES = "tr us gb de fr es it br mx jp kr ru nl se pl sa in id gr pt".split()
LOOKUP_BATCH = 120  # ids per lookup call; the API accepts a few hundred but stays friendlier here
PAUSE_S = 3.0  # iTunes starts answering 403/429 above roughly 20 requests a minute

# Chart position -> popularity on the datasets' 0..100 scale. Only 80 of the 2.19M dataset tracks sit
# above 90 and 1,124 above 80, so a country's number one lands inside that top band instead of above
# every song ever measured; charting in several countries is worth a little more than in one.
TOP_POP, BOTTOM_POP = 85, 50
MARKET_BONUS, MAX_POP = 3, 95
DECAY_PER_WEEK = 2  # points a song loses for every week it has been off every chart
FLOOR_POP = 40  # where the fade stops: still a known popularity, still above the unknown long tail

METADATA = ("name", "artists", "primary_artist", "year", "duration_ms", "explicit", "genres", "preview_url")


def chart_ids(client: httpx.Client, country: str, limit: int) -> list[str]:
    r = client.get(RSS.format(country=country, limit=limit))
    r.raise_for_status()
    return [str(x["id"]) for x in r.json()["feed"]["results"] if x.get("id")]


def lookup(client: httpx.Client, ids: list[str], country: str) -> list[dict[str, Any]]:
    r = client.get(LOOKUP, params={"id": ",".join(ids), "entity": "song", "country": country})
    r.raise_for_status()
    return [x for x in r.json().get("results", []) if x.get("wrapperType") == "track"]


def year_of(release_date: object) -> int:
    text = str(release_date or "")[:4]
    return int(text) if text.isdigit() and 1900 <= int(text) <= 2100 else 0


def popularity_for(position: int, total: int, markets: int = 1) -> int:
    """Best chart position and the number of countries charted in -> popularity."""
    base = TOP_POP if total <= 1 else TOP_POP - (TOP_POP - BOTTOM_POP) * (position - 1) / (total - 1)
    return min(MAX_POP, int(round(base + MARKET_BONUS * (markets - 1))))


def merge_runs(existing: list[dict[str, Any]], fresh: dict[str, dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Fold this run's charts into the accumulated file.

    Songs seen again take the store's current metadata and keep their peak popularity; songs that
    left every chart stay, fading DECAY_PER_WEEK points a week from that peak down to FLOOR_POP.
    """
    stamp = today.isoformat()
    rows = {r["id"]: r for r in existing}
    for r in rows.values():  # files written before history was kept
        r.setdefault("first_seen", stamp)
        r.setdefault("last_seen", stamp)
        r.setdefault("peak_popularity", r["popularity"])
    for row in fresh.values():
        old = rows.get(row["id"])
        if old is None:
            rows[row["id"]] = {**row, "first_seen": stamp, "last_seen": stamp, "peak_popularity": row["popularity"]}
            continue
        old.update({k: row[k] for k in METADATA})
        old["best_rank"] = min(old.get("best_rank", row["best_rank"]), row["best_rank"])
        old["markets"] = sorted(set(old["markets"]) | set(row["markets"]))
        old["peak_popularity"] = max(old["peak_popularity"], row["popularity"])
        old["last_seen"] = stamp
    for r in rows.values():
        weeks = (today - date.fromisoformat(r["last_seen"])).days // 7
        r["popularity"] = max(FLOOR_POP, r["peak_popularity"] - DECAY_PER_WEEK * weeks)
    return sorted(rows.values(), key=lambda r: (-r["popularity"], r["id"]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100, help="songs per country")
    ap.add_argument("--countries", nargs="*", default=COUNTRIES)
    ap.add_argument("--out", type=Path, default=RAW / "new_releases.json")
    args = ap.parse_args()

    RAW.mkdir(parents=True, exist_ok=True)
    tracks: dict[str, dict[str, Any]] = {}
    client = httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": "Caracal/1.0"})

    for country in args.countries:
        try:
            ids = chart_ids(client, country, args.limit)
        except httpx.HTTPError as exc:
            print(f"  {country}: chart failed ({type(exc).__name__}), skipping")
            continue
        rank = {tid: i + 1 for i, tid in enumerate(ids)}
        found = 0
        for start in range(0, len(ids), LOOKUP_BATCH):
            batch = ids[start : start + LOOKUP_BATCH]
            time.sleep(PAUSE_S)
            try:
                results = lookup(client, batch, country)
            except httpx.HTTPError as exc:
                print(f"  {country}: lookup failed ({type(exc).__name__})")
                continue
            for item in results:
                tid = str(item.get("trackId") or "")
                if not tid or not item.get("previewUrl"):
                    continue
                position = rank.get(tid, len(ids))
                row = tracks.get(tid)
                if row is not None:
                    row["best_rank"] = min(row["best_rank"], position)
                    if country not in row["markets"]:
                        row["markets"].append(country)
                    continue
                genre = str(item.get("primaryGenreName") or "").strip()
                tracks[tid] = {
                    "id": f"it{tid}",
                    "name": str(item.get("trackName") or ""),
                    "artists": [str(item.get("artistName") or "")],
                    "primary_artist": str(item.get("artistName") or ""),
                    "year": year_of(item.get("releaseDate")),
                    "duration_ms": int(item.get("trackTimeMillis") or 0),
                    "explicit": str(item.get("trackExplicitness")) == "explicit",
                    "genres": [genre] if genre else [],
                    "preview_url": str(item.get("previewUrl")),
                    "best_rank": position,
                    "markets": [country],
                }
                found += 1
        print(f"  {country}: {len(ids)} charted, {found} new")

    for row in tracks.values():  # charting in several countries says more than charting in one
        row["popularity"] = popularity_for(row["best_rank"], args.limit, len(row["markets"]))

    existing = json.loads(args.out.read_text()) if args.out.exists() else []
    rows = merge_runs(existing, tracks, date.today())
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    fresh_ids = {r["id"] for r in tracks.values()}
    carried = sum(1 for r in rows if r["id"] not in fresh_ids)
    years = [r["year"] for r in rows if r["year"]]
    print(f"\n{len(rows)} tracks -> {args.out}  ({len(fresh_ids)} charted this run, {carried} carried over)")
    if years:
        print(f"  years {min(years)}–{max(years)}, median {sorted(years)[len(years) // 2]}")
    print(f"  with a genre: {sum(1 for r in rows if r['genres'])}")
    print(f"  with a preview: {sum(1 for r in rows if r['preview_url'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
