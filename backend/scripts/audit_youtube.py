"""Audit YouTube resolution quality on a stratified sample of catalog tracks.

For each track: search through the YouTube Data API, pick the best candidate, then ask
YouTube's oEmbed endpoint whether that video can be embedded (401 = embedding disabled,
403 = private, 404 = gone). Prints a table and summary rates.

Needs YOUTUBE_API_KEY, and spends real quota: a search is 100 of the 10,000 units a project gets
a day, so the default sample (5 per group) is most of a day's allowance. Run it on a day nobody
needs the rest, or lower --n-per-group.

Usage: uv run python scripts/audit_youtube.py [--n-per-group 5] [--seed 1]
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import numpy as np

from caracal.catalog import get_catalog
from caracal.youtube import VideoService, pick_best, search_query


def oembed_status(video_id: str) -> int:
    try:
        r = httpx.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            timeout=10.0,
        )
        return r.status_code
    except httpx.HTTPError:
        return -1


def sample_tracks(n_per_group: int, seed: int) -> list[tuple[str, int]]:
    cat = get_catalog()
    rng = np.random.default_rng(seed)
    groups: dict[str, np.ndarray] = {}
    for lo, hi in [(1950, 1969), (1970, 1989), (1990, 2009), (2010, 2021)]:
        groups[f"{lo}s"] = np.flatnonzero((cat.year >= lo) & (cat.year <= hi) & (cat.popularity >= 30))
    for fam in ["turkish", "latin", "hip hop", "classical", "world"]:
        groups[fam] = np.flatnonzero(cat.family_masks[fam] & (cat.popularity >= 20))
    out: list[tuple[str, int]] = []
    for name, idx in groups.items():
        for i in rng.choice(idx, size=min(n_per_group, len(idx)), replace=False):
            out.append((name, int(i)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-per-group", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()

    cat = get_catalog()
    svc = VideoService()
    if not svc.available:
        print("YOUTUBE_API_KEY is not set, and there is no other way to search YouTube: nothing to audit", file=sys.stderr)
        return 2
    resolver = svc.resolvers[0]
    rows = []
    t_all = time.time()
    for group, i in sample_tracks(args.n_per_group, args.seed):
        t = cat.track_at(i)
        t0 = time.time()
        try:
            cands = resolver.search(search_query(t), limit=6)
        except Exception as exc:  # noqa: BLE001
            cands = []
            print(f"search failed for {t.name}: {exc}", file=sys.stderr)
        best = pick_best(t, cands, set())
        rows.append(
            {
                "group": group,
                "track": f"{t.primary_artist} - {t.name}",
                "dur": t.duration_ms / 1000,
                "n": len(cands),
                "video": best.video_id if best else None,
                "vdur": best.duration_s if best else None,
                "title": best.title if best else "",
                "secs": time.time() - t0,
            }
        )
    with ThreadPoolExecutor(8) as pool:
        statuses = list(pool.map(lambda r: oembed_status(r["video"]) if r["video"] else None, rows))
    for r, s in zip(rows, statuses, strict=True):
        r["oembed"] = s

    print(f"{'group':<9} {'track':<48} {'dur':>5} {'vdur':>5} {'oembed':>6} {'s':>4}  title")
    for r in rows:
        vd = f"{r['vdur']:.0f}" if r["vdur"] else "-"
        head = f"{r['group']:<9} {r['track'][:48]:<48} {r['dur']:>5.0f} {vd:>5} {str(r['oembed']):>6}"
        print(f"{head} {r['secs']:>4.1f}  {r['title'][:60]}")

    n = len(rows)
    found = sum(1 for r in rows if r["video"])
    embeddable = sum(1 for r in rows if r["oembed"] == 200)
    dur_ok = sum(1 for r in rows if r["vdur"] and abs(r["vdur"] - r["dur"]) <= 0.2 * r["dur"])
    print(
        f"\ntracks {n} · found {found} ({found / n:.0%}) · embeddable {embeddable} ({embeddable / n:.0%})"
        f" · duration within 20% {dur_ok} ({dur_ok / n:.0%}) · {time.time() - t_all:.0f}s total"
    )
    bad = [r for r in rows if r["video"] and r["oembed"] != 200]
    if bad:
        print("not embeddable / unavailable:")
        for r in bad:
            print(f"  {r['oembed']} {r['video']} {r['track'][:50]} | {r['title'][:50]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
