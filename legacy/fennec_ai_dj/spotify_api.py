# fennec_ai_dj/spotify_api.py
"""
Spotify helper layer
2025-05-02
• user-top-read scope included
• robust genre search (tracks_for_genre)
• language search (search_tracks_by_language)
• album/cover/year/popularity enrichment
"""

from __future__ import annotations

import os, base64, random, urllib.parse, requests
from dotenv import load_dotenv
from fastapi import HTTPException

# ───────────────────────────  ENV  ──────────────────────────────────────────
load_dotenv()
SPOTIFY_CLIENT_ID     = os.getenv("SPOTIFY_CLIENT_ID")
SPOTIFY_CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET")
SPOTIFY_REDIRECT_URI  = os.getenv("SPOTIFY_REDIRECT_URI")

if not all([SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET, SPOTIFY_REDIRECT_URI]):
    raise ValueError("Spotify API credentials missing!")

# ────────────────────────  OAUTH HELPERS  ───────────────────────────────────
def get_spotify_auth_url() -> str:
    scopes = (
        "streaming user-read-email user-read-private user-read-playback-state "
        "user-modify-playback-state user-read-currently-playing user-library-read "
        "user-read-recently-played user-top-read"
    )
    return (
        "https://accounts.spotify.com/authorize"
        f"?response_type=code&client_id={SPOTIFY_CLIENT_ID}"
        f"&scope={urllib.parse.quote(scopes)}"
        f"&redirect_uri={urllib.parse.quote(SPOTIFY_REDIRECT_URI)}"
    )

def get_access_token(code: str) -> dict:
    auth = base64.b64encode(f"{SPOTIFY_CLIENT_ID}:{SPOTIFY_CLIENT_SECRET}".encode()).decode()
    r = requests.post(
        "https://accounts.spotify.com/api/token",
        headers={
            "Authorization": f"Basic {auth}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": SPOTIFY_REDIRECT_URI,
        },
    )
    return r.json()

def _hdr(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}

def get_current_spotify_user_id(tok: str) -> str:
    r = requests.get("https://api.spotify.com/v1/me", headers=_hdr(tok))
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    return r.json().get("id")

# ─────────────────────  USER SEED COLLECTORS  ───────────────────────────────
def get_user_saved_track_ids(tok: str, limit: int = 20) -> list[str]:
    r = requests.get(
        "https://api.spotify.com/v1/me/tracks",
        headers=_hdr(tok),
        params={"limit": limit},
    )
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    return [i["track"]["id"] for i in r.json().get("items", []) if i.get("track")]

def get_user_recent_track_ids(tok: str, limit: int = 20) -> list[str]:
    r = requests.get(
        "https://api.spotify.com/v1/me/player/recently-played",
        headers=_hdr(tok),
        params={"limit": limit},
    )
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    return [i["track"]["id"] for i in r.json().get("items", []) if i.get("track")]

def get_user_top_track_ids(
    tok: str, limit: int = 20, time_range: str = "medium_term"
) -> list[str]:
    r = requests.get(
        "https://api.spotify.com/v1/me/top/tracks",
        headers=_hdr(tok),
        params={"limit": limit, "time_range": time_range},
    )
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    return [t["id"] for t in r.json().get("items", [])]

# ───────────────────────  COMMON FORMATTER  ─────────────────────────────────
def _fmt(items: list[dict]) -> list[dict]:
    """Return a lightweight dict compatible with the front-end."""
    out = []
    for t in items:
        album = t.get("album", {})
        img   = album.get("images", [])
        out.append(
            {
                "id": t["id"],
                "name": t["name"],
                "artists": [{"name": t["artists"][0]["name"]}],
                "album": {
                    "name": album.get("name", "Unknown"),
                    "images": [{"url": img[0]["url"] if img else ""}],
                },
                "uri": f"spotify:track:{t['id']}",
            }
        )
    return out

# ───────────────────  GENRE-BASED RECOMMENDER  ─────────────────────────────
_GENRE_SYNONYM = {
    "rap": "hip-hop",
    "hiphop": "hip-hop",
    "r&b": "r-n-b",
    "lofi": "lo-fi",
}
_seed_cache: list[str] | None = None

def get_seed_genres(tok: str) -> list[str]:
    global _seed_cache
    if _seed_cache is None:
        r = requests.get(
            "https://api.spotify.com/v1/recommendations/available-genre-seeds",
            headers=_hdr(tok),
        )
        _seed_cache = r.json().get("genres", []) if r.status_code == 200 else []
    return _seed_cache

def _recommend_by_seed(tok: str, genre: str, limit: int) -> list[dict]:
    r = requests.get(
        "https://api.spotify.com/v1/recommendations",
        headers=_hdr(tok),
        params={"seed_genres": genre, "limit": min(limit * 8, 100)},
    )
    if r.status_code != 200:
        return []
    pool = r.json().get("tracks", [])
    random.shuffle(pool)
    return _fmt(pool[:limit])

def tracks_for_genre(tok: str, genre: str, limit: int = 20) -> list[dict]:
    """
    Up to *limit* tracks that genuinely match *genre*.
    Tries recommendation seeds first, falls back to text search.
    """
    g = _GENRE_SYNONYM.get(genre.lower(), genre.lower())

    # preferred: recommendation API with seed genre
    if g in get_seed_genres(tok):
        recs = _recommend_by_seed(tok, g, limit)
        if recs:
            return recs

    # fallback: full-text search by genre
    q = f'genre:"{g}"'
    r = requests.get(
        "https://api.spotify.com/v1/search",
        headers=_hdr(tok),
        params={"q": q, "type": "track", "limit": 50},
    )
    if r.status_code != 200:
        return []

    items = r.json().get("tracks", {}).get("items", [])
    random.shuffle(items)

    # still empty? special-case rap → hip-hop synonym
    if not items and g == "rap":
        return _recommend_by_seed(tok, "hip-hop", limit)

    return _fmt(items[:limit])

# ───────────────────  LANGUAGE-BASED SEARCH  ───────────────────────────────
def search_tracks_by_language(tok: str, language: str, limit: int = 20) -> list[dict]:
    q = f"language:{language}"
    r = requests.get(
        "https://api.spotify.com/v1/search",
        headers=_hdr(tok),
        params={"q": q, "type": "track", "limit": min(limit, 50)},
    )
    if r.status_code != 200:
        # fallback: plain keyword search
        r = requests.get(
            "https://api.spotify.com/v1/search",
            headers=_hdr(tok),
            params={"q": f'"{language}"', "type": "track", "limit": min(limit, 50)},
        )
    if r.status_code != 200:
        return []
    items = r.json().get("tracks", {}).get("items", [])
    random.shuffle(items)
    return _fmt(items[:limit])

# ─────────────────────  RECENTLY PLAYED (legacy)  ───────────────────────────
def get_recently_played_tracks(tok: str) -> list[dict]:
    r = requests.get(
        "https://api.spotify.com/v1/me/player/recently-played",
        headers=_hdr(tok),
        params={"limit": 20},
    )
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    out = []
    for it in r.json().get("items", []):
        tr = it.get("track", {})
        album = tr.get("album", {})
        img   = album.get("images", [])
        out.append(
            {
                "id": tr.get("id"),
                "name": tr.get("name"),
                "artist": tr.get("artists", [{}])[0].get("name", ""),
                "album": album.get("name", ""),
                "popularity": tr.get("popularity", 0),
                "image": img[0]["url"] if img else "",
            }
        )
    return out

# ────────────────────  METADATA / AUDIO FEATURES  ───────────────────────────
def _year_from_date(date_str: str) -> int:
    """Spotify dates come as YYYY or YYYY-MM-DD; extract the year."""
    try:
        return int(date_str[:4])
    except Exception:
        return 0

def get_track_metadata(track_id: str, tok: str) -> dict:
    r = requests.get(f"https://api.spotify.com/v1/tracks/{track_id}", headers=_hdr(tok))
    if r.status_code != 200:
        return {}
    d = r.json()
    album = d.get("album", {})
    imgs  = album.get("images", [])
    return {
        "album_name": album.get("name", "Unknown"),
        "image_url": imgs[0]["url"] if imgs else "",
        "year": _year_from_date(album.get("release_date", "")),
        "popularity": d.get("popularity", 0),
    }

_meta_cache: dict[str, dict] = {}

def get_tracks_metadata(ids: list[str], tok: str) -> dict[str, dict]:
    """Batch variant with in-process cache."""
    out = {tid: _meta_cache[tid] for tid in ids if tid in _meta_cache}
    missing = [tid for tid in ids if tid not in _meta_cache]
    if not missing:
        return out

    r = requests.get(
        "https://api.spotify.com/v1/tracks",
        headers=_hdr(tok),
        params={"ids": ",".join(missing)},
    )
    if r.status_code != 200:
        return out

    for obj in r.json().get("tracks", []):
        album = obj.get("album", {})
        imgs  = album.get("images", [])
        meta  = {
            "album_name": album.get("name", "Unknown"),
            "image_url": imgs[0]["url"] if imgs else "",
            "year": _year_from_date(album.get("release_date", "")),
            "popularity": obj.get("popularity", 0),
        }
        _meta_cache[obj["id"]] = meta
        out[obj["id"]] = meta
    return out

def get_audio_features(ids: list[str], tok: str) -> dict[str, dict]:
    """Return {track_id → audio-feature-dict} for up to 100 IDs."""
    if not ids:
        return {}
    r = requests.get(
        "https://api.spotify.com/v1/audio-features",
        headers=_hdr(tok),
        params={"ids": ",".join(ids[:100])},
    )
    feats = r.json().get("audio_features", []) if r.status_code == 200 else []
    return {f["id"]: f for f in feats if f}
