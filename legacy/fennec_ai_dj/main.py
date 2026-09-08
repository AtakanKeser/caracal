# fennec_ai_dj/main.py
"""
Back-end API – fully rule-aware
2025-05-02
"""
from __future__ import annotations
import logging, random
import requests, time
from typing import Optional, List, Dict, Any
from collections import defaultdict

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from fennec_ai_dj.spotify_api import (
    get_spotify_auth_url, get_access_token, get_current_spotify_user_id,
    get_user_saved_track_ids, get_user_recent_track_ids, get_user_top_track_ids,
    tracks_for_genre, search_tracks_by_language, get_tracks_metadata,
    get_audio_features
)
from fennec_ai_dj.local_ml.local_song_recommender import (
    get_recommendations_from_local_model, recommend_by_user_profile,
    recommend_by_filters, df as local_df
)
from fennec_ai_dj.user_feedback_store import (
    store_feedback, get_liked_songs, get_disliked_songs
)
from fennec_ai_dj.gpt_command_interpreter import interpret_command


app = FastAPI()
logger = logging.getLogger("uvicorn.error")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"],
)

# ──────────────────────────── MODELS ────────────────────────────────────────
class Feedback(BaseModel):
    user_id: str; track_id: str; feedback: str

class Command(BaseModel):
    user_id: str; message: str; access_token: Optional[str] = None


# ──────────────────────────── HELPERS ───────────────────────────────────────
AUDIO_COLS = ["danceability","energy","valence","acousticness","tempo"]
WEIGHTS = {"spotify":1,"top":2,"like":3,"dislike":-3}

USER_QUEUE: dict[str,list[dict]] = defaultdict(list)

def _queue(uid:str,recs:list[dict]): USER_QUEUE[uid]=recs
def _pop(uid:str): q=USER_QUEUE[uid]; return q.pop(0) if q else None

def _weighted_profile(df):
    if df.empty or df["w"].sum()==0: return None
    return {c:(df[c]*df["w"]).sum()/df["w"].sum() for c in AUDIO_COLS}

def _strip_disliked(recs,bad:set[str]): return [t for t in recs if t["id"] not in bad]

def _oembed_image(track_id: str) -> str:
    url = f"https://open.spotify.com/oembed?url=spotify:track:{track_id}"
    try:
        r = requests.get(url, timeout=3)
        if r.status_code == 200:
            return r.json().get("thumbnail_url", "")
    except Exception:
        pass
    return ""

def _enrich(recs: list[dict], tok: str | None):
    """
    1. Try the official /v1/tracks batch (quick, 50 IDs at once).
    2. If it 429s or returns blanks, fall back to open.spotify.com/oembed
       one-by-one (rarely rate-limited).
    """
    if not recs:
        return recs

    # --- Step 1 : normal batch ---------------------------------------------
    need = [t["id"] for t in recs
            if not t.get("album", {}).get("images")
            or not t["album"]["images"][0].get("url")]

    if tok and need:
        meta = get_tracks_metadata(need, tok)      # 0–1 call
    else:
        meta = {}

    still_missing = []

    for t in recs:
        alb = t.setdefault("album", {})
        alb.setdefault("images", [{"url": ""}])
        m = meta.get(t["id"])
        if m and m.get("image_url"):
            alb["images"][0]["url"] = m["image_url"]
        if not alb["images"][0]["url"]:
            still_missing.append(t["id"])

    # --- Step 2 : oEmbed fallback ------------------------------------------
    for tid in still_missing:
        url = _oembed_image(tid)
        if url:
            for t in recs:
                if t["id"] == tid:
                    t["album"]["images"][0]["url"] = url
                    break
        else:
            time.sleep(0.05)   # tiny courtesy delay

    return recs



# ───────────────────  NUMERIC / DATE FILTERS on SPOTIFY SET  ────────────────
def _passes(rule, val)->bool:
    op,ref = rule["op"], rule["value"]
    if op=="between": return ref[0]<=val<=ref[1]
    if op==">":  return val>ref
    if op==">=": return val>=ref
    if op=="<":  return val<ref
    if op=="<=": return val<=ref
    if op=="==": return val==ref
    return True

def _filter_spotify_tracks(tracks:list[dict], filters:list[dict], tok:str)->list[dict]:
    """Apply year / popularity / audio-feature rules to Spotify result set."""
    needed_audio = {f["feature"] for f in filters if f["feature"] in
                    {"tempo","danceability","energy","valence","acousticness",
                     "instrumentalness","speechiness","liveness","loudness","duration_ms"}}
    ids = [t["id"] for t in tracks]
    feats = get_audio_features(ids, tok) if needed_audio else {}
    meta  = get_tracks_metadata(ids, tok)

    out=[]
    for t in tracks:
        ok=True
        m = meta.get(t["id"], {})
        af = feats.get(t["id"], {})
        for r in filters:
            f=r["feature"]
            if f=="genre":        continue   # already satisfied
            if f=="language":     continue
            if f=="year":         val=m.get("year",0)
            elif f=="popularity": val=m.get("popularity",0)
            else:                 val=af.get(f)
            if val is None:
                ok=False; break
            if not _passes(r,val):
                ok=False; break
        if ok: out.append(t)
    return out

# ───────────────────────────  ROUTES  ───────────────────────────────────────
@app.get("/login")
def login(): return {"url":get_spotify_auth_url()}

@app.get("/callback")
def callback(code:str):
    tok=get_access_token(code)
    uid=get_current_spotify_user_id(tok["access_token"])
    return RedirectResponse(f"http://localhost:5501/?access_token={tok['access_token']}&user_id={uid}")

@app.post("/feedback")
def feedback(fb:Feedback):
    if fb.feedback not in {"like","dislike"}:
        raise HTTPException(400,"feedback must be like|dislike")
    store_feedback(fb.user_id,fb.track_id,fb.feedback)
    return {"msg":"ok"}

@app.get("/recommendations")
def recommendations(access_token:str=Query(...), user_id:str=Query(...)):
    nxt=_pop(user_id)
    if nxt: return {"recommendations":[nxt]}

    dislikes=set(get_disliked_songs(user_id)); likes=set(get_liked_songs(user_id))
    saved_recent,top=[],[]
    try:
        saved_recent=list(dict.fromkeys(
            get_user_saved_track_ids(access_token,25)+
            get_user_recent_track_ids(access_token,25)))
    except Exception as e: logger.warning("saved/recent:%s",e)
    try:
        top=get_user_top_track_ids(access_token,20)
    except Exception as e: logger.warning("top:%s",e)

    id2w = ({tid:WEIGHTS["spotify"] for tid in saved_recent} |
            {tid:WEIGHTS["top"]     for tid in top} |
            {tid:WEIGHTS["like"]    for tid in likes} |
            {tid:WEIGHTS["dislike"] for tid in dislikes})

    if not id2w:
        recs=_enrich(get_recommendations_from_local_model(),access_token)
        return {"recommendations":_strip_disliked(recs,dislikes)}

    subset=local_df[local_df["id"].isin(id2w)].copy()
    subset["w"]=subset["id"].map(id2w).fillna(0)
    profile=_weighted_profile(subset)

    recs=(recommend_by_user_profile(profile)
          if profile else get_recommendations_from_local_model())

    return {"recommendations":_strip_disliked(_enrich(recs,access_token),dislikes)}

@app.post("/command")
def command(cmd:Command):
    obj=interpret_command(cmd.message)
    logger.info("🧠 interpreted: %s",obj)

    if obj.get("intent")=="control":
        return obj

    filters:List[Dict[str,Any]]=obj.get("filters",[])
    limit=obj.get("limit",20)

    genre_f=next((f for f in filters if f["feature"]=="genre"),None)
    lang_f =next((f for f in filters if f["feature"]=="language"),None)

    if genre_f:
        recs=tracks_for_genre(cmd.access_token, genre_f["value"], limit)
        recs=_filter_spotify_tracks(recs,filters,cmd.access_token)
        recs = _enrich(recs, cmd.access_token) 
        return {"recommendations":recs[:limit]}

    if lang_f and len(filters)==1:
        recs=search_tracks_by_language(cmd.access_token, lang_f["value"], limit)
        recs = _enrich(recs, cmd.access_token) 
        return {"recommendations":recs}

    # local engine for purely numeric queries
    disliked=set(get_disliked_songs(cmd.user_id))
    recs=recommend_by_filters(filters,limit)
    recs=_strip_disliked(_enrich(recs,cmd.access_token),disliked)
    return {"recommendations":recs}
