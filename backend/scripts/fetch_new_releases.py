"""Pull what people are listening to right now into data/raw/new_releases.json.

The datasets behind the catalog stop in 2021 because Spotify closed the audio-features endpoints in
November 2024, so nothing newer can be had with the nine features attached. Current music has to
come from the stores instead: Apple publishes a most-played feed per country, and its lookup API
fills in release date, genre, duration and a preview URL. Popularity is derived from the chart
position, which is the only popularity signal a store hands out.

These rows arrive without audio features. build_catalog.py keeps them anyway and marks them
`has_features = false`: they are reachable by name, genre and year, they just cannot take part in
audio similarity until something computes features from the preview.

Usage: uv run --directory backend python scripts/fetch_new_releases.py [--limit 100]
"""

from __future__ import annotations

import argparse
import json
import time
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


def popularity_for(position: int, total: int) -> int:
    """Chart position -> a 55..100 popularity, on the same scale the datasets use."""
    if total <= 1:
        return 100
    return int(round(100 - 45 * (position - 1) / (total - 1)))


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
                pop = popularity_for(rank.get(tid, len(ids)), len(ids))
                row = tracks.get(tid)
                if row is not None:
                    # charting in several countries says more than charting in one
                    row["popularity"] = max(row["popularity"], pop)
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
                    "popularity": pop,
                    "duration_ms": int(item.get("trackTimeMillis") or 0),
                    "explicit": str(item.get("trackExplicitness")) == "explicit",
                    "genres": [genre] if genre else [],
                    "preview_url": str(item.get("previewUrl")),
                    "markets": [country],
                }
                found += 1
        print(f"  {country}: {len(ids)} charted, {found} new")

    rows = sorted(tracks.values(), key=lambda r: -r["popularity"])
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    years = [r["year"] for r in rows if r["year"]]
    print(f"\n{len(rows)} tracks -> {args.out}")
    if years:
        print(f"  years {min(years)}–{max(years)}, median {sorted(years)[len(years) // 2]}")
    print(f"  with a genre: {sum(1 for r in rows if r['genres'])}")
    print(f"  with a preview: {sum(1 for r in rows if r['preview_url'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
