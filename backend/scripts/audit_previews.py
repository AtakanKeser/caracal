"""Measure free-tier coverage: how many sampled catalog tracks get a 30-second preview.

Uses the same stratified sample as audit_youtube.py and resolves through the preview service
(iTunes first, Deezer as fallback, cached in the real database), paced under the iTunes rate
limit.

Usage: uv run python scripts/audit_previews.py [--country tr] [--n-per-group 5] [--seed 1] [--rpm 18]
"""

from __future__ import annotations

import argparse
import time

from audit_youtube import sample_tracks

from caracal import db as dbm
from caracal.catalog import get_catalog
from caracal.db import get_engine
from caracal.previews import PreviewUnavailableNow, get_preview_service


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--country", default="tr")
    ap.add_argument("--n-per-group", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--rpm", type=float, default=18.0, help="pace to stay under the iTunes rate limit")
    args = ap.parse_args()

    cat = get_catalog()
    get_engine()
    svc = get_preview_service()
    rows = sample_tracks(args.n_per_group, args.seed)
    found = dur_ok = limited = 0
    providers: dict[str, int] = {}
    pause = 60.0 / max(args.rpm, 1.0)
    t_all = time.time()
    print(f"{'group':<9} {'track':<48} {'dur':>5} {'pdur':>5}  provider  match")
    with dbm._SessionLocal() as session:
        for group, i in rows:
            t = cat.track_at(i)
            t0 = time.time()
            try:
                link = svc.resolve(t, args.country, session)
            except PreviewUnavailableNow:
                limited += 1
                link = None
            if link:
                found += 1
                providers[link.provider or "?"] = providers.get(link.provider or "?", 0) + 1
                if link.duration_s and abs(link.duration_s - t.duration_ms / 1000) <= 0.2 * t.duration_ms / 1000:
                    dur_ok += 1
            label = f"{t.primary_artist[:20]} - {t.name[:26]}"
            pd = f"{link.duration_s}" if link and link.duration_s else "-"
            prov = (link.provider or "?") if link else "—"
            title = link.title[:38] if link and link.title else "—"
            print(f"{group:<9} {label:<48} {t.duration_ms / 1000:>5.0f} {pd:>5}  {prov:<8}  {title}")
            time.sleep(max(0.0, pause - (time.time() - t0)))
    n = len(rows)
    summary = f"preview found {found} ({found / n:.0%}) · duration within 20% {dur_ok} ({dur_ok / n:.0%}) · limited {limited}"
    print(f"\ntracks {n} · {summary} · providers {providers} · {time.time() - t_all:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
