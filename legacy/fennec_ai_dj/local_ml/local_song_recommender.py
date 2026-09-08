# fennec_ai_dj/local_ml/local_song_recommender.py
"""
Local recommender with full FILTER-DSL support
2025-05-03  • robust year extraction from release_date
"""

from __future__ import annotations
import os, random, re, copy
import pandas as pd, joblib

BASE_DIR    = os.path.dirname(__file__)
DATA_PATH   = os.path.join(BASE_DIR, "cleaned_tracks.csv")
SCALER_PATH = os.path.join(BASE_DIR, "scaler.pkl")
KMEANS_PATH = os.path.join(BASE_DIR, "kmeans_model.pkl")

# ───────────────────────────  LOAD CSV  ─────────────────────────────────────
df = pd.read_csv(DATA_PATH)

# create ‘year’ column if missing (handles YYYY-MM-DD strings)
if "year" not in df.columns and "release_date" in df.columns:
    df["year"] = (
        pd.to_numeric(df["release_date"].astype(str).str[:4], errors="coerce")
        .fillna(0)
        .astype(int)
    )

# ───────────────────────────  MODELS  ───────────────────────────────────────
scaler = joblib.load(SCALER_PATH)
kmeans = joblib.load(KMEANS_PATH)

STANDARD_FEATURES: set[str] = {
    "year",                         # ←  decade filters depend on this
    "tempo", "danceability", "energy", "valence", "acousticness",
    "instrumentalness", "speechiness", "liveness", "loudness",
    "popularity", "duration_ms",
}
_SCALE_1K = {
    "danceability", "energy", "valence", "acousticness",
    "speechiness", "liveness",
}

# ───────────────────────────  UTILITIES  ────────────────────────────────────
def _fmt(sub: pd.DataFrame, limit: int) -> list[dict]:
    sample = sub.sample(min(limit, len(sub)))
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "artists": [{"name": r["artists"]}],
            "album": {
                "name": r.get("album", "Unknown"),
                "images": [{"url": r.get("image_url", "")}],
            },
            "uri": f"spotify:track:{r['id']}",
        }
        for _, r in sample.iterrows()
    ]

# ───────────────────────────  FILTER ENGINE  ───────────────────────────────
def recommend_by_filters(rules: list[dict], limit: int = 20) -> list[dict]:
    """
    Handle all numeric + year rules locally.  Genre/language handled upstream.
    """
    numeric_rules = [r for r in rules if r.get("feature") in STANDARD_FEATURES]
    if not numeric_rules:
        return recommend_by_mood("energetic", limit)

    working = df
    for rule in numeric_rules:
        f, op, val = rule["feature"], rule["op"], rule["value"]
        if f not in working.columns:
            continue

        if op == "between" and isinstance(val, list) and len(val) == 2:
            lo, hi = float(val[0]), float(val[1])
            working = working[(working[f] >= lo) & (working[f] <= hi)]
            continue

        val = float(val)
        if f in _SCALE_1K and val > 0.01:
            val *= 0.001

        if   op == ">":  working = working[working[f] >  val]
        elif op == ">=": working = working[working[f] >= val]
        elif op == "<":  working = working[working[f] <  val]
        elif op == "<=": working = working[working[f] <= val]
        elif op == "==": working = working[working[f] == val]

    if not working.empty:
        return _fmt(working, limit)

    # progressive relaxation ±25 %
    relax = copy.deepcopy(numeric_rules)
    for step in (0.25, 0.5, 0.75):
        sub = df
        for r in relax:
            f, op, v = r["feature"], r["op"], float(r["value"])
            if f in _SCALE_1K and v > 0.01:
                v *= 0.001
            if op in (">", ">="):
                v *= (1 - step)   # lower threshold
            elif op in ("<", "<="):
                v *= (1 + step)   # raise threshold

            if   op == ">":  sub = sub[sub[f] >  v]
            elif op == ">=": sub = sub[sub[f] >= v]
            elif op == "<":  sub = sub[sub[f] <  v]
            elif op == "<=": sub = sub[sub[f] <= v]
        if not sub.empty:
            return _fmt(sub, limit)

    return recommend_by_mood(random.choice(["happy", "sad", "energetic", "calm", "dark"]), limit)

# ───────────────────────────  OTHER RECOMMENDERS  ───────────────────────────
def recommend_by_mood(mood: str, count: int = 20):
    mapping = {"happy": 0, "sad": 1, "energetic": 2, "calm": 3, "dark": 4}
    sub = df[df["mood_cluster"] == mapping.get(mood.lower(), 2)]
    return _fmt(sub, count) if not sub.empty else []

def recommend_by_user_profile(profile: dict, count: int = 20):
    vec = pd.DataFrame([profile])[
        ["danceability", "energy", "valence", "acousticness", "tempo"]
    ]
    cl = kmeans.predict(scaler.transform(vec))[0]
    sub = df[df["mood_cluster"] == cl]
    return _fmt(sub, count) if not sub.empty else []

def get_recommendations_from_local_model(count: int = 20):
    return recommend_by_mood(
        random.choice(["happy", "sad", "energetic", "calm", "dark"]), count
    )
