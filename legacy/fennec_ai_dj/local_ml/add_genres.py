#!/usr/bin/env python3
# add_genres.py

import os, time, json, requests
import pandas as pd
from datetime import datetime, timedelta
from dotenv import load_dotenv

# ─── CONFIG ───────────────────────────────────────────────────────────────────
load_dotenv()  # expects SPOTIFY_CLIENT_ID & SPOTIFY_CLIENT_SECRET

CLIENT_ID     = os.getenv("SPOTIFY_CLIENT_ID")
CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET")
INPUT_CSV     = "cleaned_tracks.csv"
OUTPUT_CSV    = "cleaned_tracks_with_genres.csv"
STATE_FILE    = "add_genres_state.json"
BATCH_SIZE    = 50     # tracks per batch
SLEEP_BETWEEN = 0.5    # seconds between batches

if not CLIENT_ID or not CLIENT_SECRET:
    raise RuntimeError("Set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET in .env")

# ─── STATE LOAD/STORE ─────────────────────────────────────────────────────────
if os.path.exists(STATE_FILE):
    with open(STATE_FILE, "r") as f:
        state = json.load(f)
else:
    state = {
        "idx":         0,     # next track index
        "genres":     [],     # collected genre lists
        "token_info": {}      # will hold access_token & expiry
    }

def save_state():
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

# ─── TOKEN MANAGEMENT ─────────────────────────────────────────────────────────
def get_token():
    now = datetime.utcnow()
    ti  = state.get("token_info", {})
    exp = ti.get("expires_at")
    if not exp or now >= datetime.fromisoformat(exp):
        r = requests.post(
            "https://accounts.spotify.com/api/token",
            data={"grant_type": "client_credentials"},
            auth=(CLIENT_ID, CLIENT_SECRET)
        )
        r.raise_for_status()
        j = r.json()
        expiry = now + timedelta(seconds=j["expires_in"] - 60)
        state["token_info"] = {
            "access_token": j["access_token"],
            "expires_at":   expiry.isoformat()
        }
        save_state()
    return state["token_info"]["access_token"]

# ─── BACKOFF HELPER ────────────────────────────────────────────────────────────
def backoff_request(method, url, **kwargs):
    for attempt in range(1, 4):
        headers = kwargs.setdefault("headers", {})
        headers["Authorization"] = f"Bearer {get_token()}"
        r = requests.request(method, url, **kwargs)
        if r.status_code == 200:
            return r
        wait = 2 ** attempt
        print(f"  ▶ {r.status_code} at {url}; backing off {wait}s (try {attempt}/3)")
        time.sleep(wait)
    print(f"  ▶ Giving up on {url}")
    return r

# ─── MAIN LOOP ─────────────────────────────────────────────────────────────────
df = pd.read_csv(INPUT_CSV)
n  = len(df)
print(f"Starting at idx {state['idx']}/{n}")

total_with = 0

while state["idx"] < n:
    start = state["idx"]
    end   = min(n, start + BATCH_SIZE)
    batch_ids = df["id"].iloc[start:end].tolist()
    print(f"[{start}/{n}] Fetching {len(batch_ids)} tracks…")

    # 1) get track → artist IDs
    r1 = backoff_request("GET",
        "https://api.spotify.com/v1/tracks",
        params={"ids": ",".join(batch_ids)}
    )
    tracks = r1.json().get("tracks", [])
    artist_ids = [t["artists"][0]["id"] if t else None for t in tracks]
    uniq_artists = list(dict.fromkeys(a for a in artist_ids if a))

    # 2) get artist genres in sub-batches of 50
    genres_map = {}
    for i in range(0, len(uniq_artists), 50):
        sub = uniq_artists[i : i+50]
        print(f"   → Fetching genres for {len(sub)} artists…")
        r2 = backoff_request("GET",
            "https://api.spotify.com/v1/artists",
            params={"ids": ",".join(sub)}
        )
        try:
            artists = r2.json().get("artists", [])
        except ValueError:
             # Spotify sometimes returns an HTML error page; treat as “no data”
            artists = []

        for art in artists:
            genres_map[art.get("id")] = art.get("genres", [])


    # 3) assign to each track, collect
    batch_genres = []
    for tid, aid in zip(batch_ids, artist_ids):
        gs = genres_map.get(aid, [])
        batch_genres.append(gs)
        state["genres"].append(gs)

    # 4) report batch stats
    with_count = sum(1 for gs in batch_genres if gs)
    total_with += with_count
    print(f"   ↳ {with_count}/{len(batch_genres)} tracks got ≥1 genre; total so far: {total_with}/{state['idx']+len(batch_genres)}")

    # 5) advance & persist
    state["idx"] += len(batch_ids)
    save_state()
    time.sleep(SLEEP_BETWEEN)

# ─── FINALIZE ──────────────────────────────────────────────────────────────────
print("✅ All done—writing output CSV…")
df["genres"] = state["genres"]
df.to_csv(OUTPUT_CSV, index=False)
os.remove(STATE_FILE)
print(f"🎉 Wrote {OUTPUT_CSV}")
