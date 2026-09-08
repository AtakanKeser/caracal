"""Pre-resolve previews for the most popular tracks so listeners rarely wait on a provider.

Respects the iTunes rate limit (about 20 requests a minute per IP) by pacing requests, skips
tracks already cached for the storefront, and can be stopped and resumed at any time.

Usage: uv run python scripts/warm_previews.py --country tr --top 2000 --rpm 18
"""

from __future__ import annotations

import argparse
import time

import numpy as np
from sqlalchemy import select

from caracal import db as dbm
from caracal.catalog import get_catalog
from caracal.db import PreviewLink, get_engine
from caracal.previews import PreviewUnavailableNow, get_preview_service


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--country", default="us")
    ap.add_argument("--top", type=int, default=2000, help="most popular N tracks")
    ap.add_argument("--rpm", type=float, default=18.0, help="requests per minute ceiling")
    ap.add_argument("--max-seconds", type=float, default=0, help="stop after this many seconds (0 = run to the end)")
    args = ap.parse_args()

    cat = get_catalog()
    get_engine()
    svc = get_preview_service()
    order = np.argsort(-cat.popularity)[: args.top]
    with dbm._SessionLocal() as session:
        cached = set(
            session.execute(select(PreviewLink.track_id).where(PreviewLink.country == args.country.lower()[:2])).scalars().all()
        )
        todo = [int(i) for i in order if cat.ids[i] not in cached]
        print(f"{len(todo)} of the top {args.top} tracks still need a preview on '{args.country}'")
        pause = 60.0 / max(args.rpm, 1.0)
        t_start = time.time()
        found = missing = 0
        for n, i in enumerate(todo, 1):
            track = cat.track_at(i)
            t0 = time.time()
            try:
                link = svc.resolve(track, args.country, session)
                if link is not None:
                    found += 1
                else:
                    missing += 1
            except PreviewUnavailableNow:
                print("  rate limited everywhere; sleeping 60 s")
                time.sleep(60)
            if n % 20 == 0:
                print(f"  {n}/{len(todo)} · found {found} · missing {missing} · {time.time() - t_start:.0f}s")
            if args.max_seconds and time.time() - t_start > args.max_seconds:
                print("time budget reached, stopping (re-run to continue)")
                break
            time.sleep(max(0.0, pause - (time.time() - t0)))
        print(f"done: found {found}, missing {missing}, {time.time() - t_start:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
