"""End-to-end smoke test against a running backend (real catalog).

The video step is a real YouTube search when YOUTUBE_API_KEY is set, and a 404 otherwise.

Usage: uv run python scripts/smoke.py [http://localhost:8010]
"""

from __future__ import annotations

import sys
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8010"


def row(it: dict) -> str:
    t = it["track"]
    fams = ", ".join(t["families"][:2])
    return f"  {t['name'][:36]:<36} | {t['primary_artist'][:22]:<22} | {t['year']} | {fams:<18} | {it['reason']}"


def main() -> int:
    c = httpx.Client(base_url=BASE, timeout=60.0)
    for _ in range(60):
        try:
            if c.get("/health").status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    else:
        print("backend did not come up", file=sys.stderr)
        return 1
    print("health:", c.get("/health").json())

    pid = c.post("/profiles", json={"name": "Smoke"}).json()["id"]
    ob = c.put(
        f"/profiles/{pid}/onboarding",
        json={"families": ["rock", "hip hop", "turkish"], "decades": [1990, 2000], "moods": ["energetic"], "seed_track_ids": []},
    ).json()["onboarding"]
    print("onboarding:", ob)

    q = c.post(f"/profiles/{pid}/queue", json={"size": 6}).json()
    print(f"\nqueue → label={q['label']!r} cold={q['cold_start']} pool={q['pool_size']}")
    for it in q["items"]:
        print(row(it))

    for msg in [
        "play some sad 90s hip hop",
        "bana enerjik türkçe bir şeyler aç",
        "energetic workout music from the 2000s, nothing explicit",
    ]:
        t0 = time.time()
        d = c.post(f"/profiles/{pid}/command", json={"message": msg}).json()
        i = d["intent"]
        print(f"\ncommand {msg!r} [{time.time() - t0:.2f}s] → {i['kind']} via {i['provider']} | {i['reply']}")
        print("  filters:", i["filters"])
        if d["queue"]:
            qq = d["queue"]
            print(f"  label={qq['label']!r} relaxed={qq['relaxed']} pool={qq['pool_size']}")
            for it in qq["items"][:5]:
                print(row(it))

    d = c.post(f"/profiles/{pid}/command", json={"message": "play bohemian rhapsody by queen"}).json()
    print(f"\ncommand play → {d['intent']['kind']} | {d['intent']['reply']}")
    for it in d["queue"]["items"][:4]:
        print(row(it))
    tid = d["queue"]["items"][0]["track"]["id"]

    t0 = time.time()
    v = c.get(f"/catalog/tracks/{tid}/video")
    print(f"\nvideo (first, {time.time() - t0:.1f}s):", v.status_code, v.json())
    t0 = time.time()
    v = c.get(f"/catalog/tracks/{tid}/video")
    print(f"video (cached, {time.time() - t0:.3f}s):", v.json().get("video_id"))

    c.post(f"/profiles/{pid}/plays", json={"track_id": tid, "video_id": v.json().get("video_id")})
    c.post(f"/profiles/{pid}/feedback", json={"track_id": tid, "kind": "like"})
    hist = c.get(f"/profiles/{pid}/history").json()
    print("history:", [(h["track"]["name"], h["feedback"]) for h in hist])

    q = c.post(f"/profiles/{pid}/queue", json={"size": 4}).json()
    print(f"\nqueue after like → label={q['label']!r} cold={q['cold_start']}")
    for it in q["items"]:
        print(row(it))

    d = c.post(f"/profiles/{pid}/command", json={"message": "surprise me"}).json()
    print(f"\nreset → {d['intent']['kind']} | label={d['queue']['label']!r}")
    for it in d["queue"]["items"][:4]:
        print(row(it))
    print("\nprofile:", c.get(f"/profiles/{pid}").json()["stats"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
