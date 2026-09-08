"""Taste modelling and queue generation.

A listener's taste is a unit vector in the catalog's audio-feature space built from
explicit signals (likes, dislikes), implicit signals (skips, completions) and the
onboarding answers. Every candidate track is scored with a handful of additive terms,
then a short queue is picked greedily with artist diversity.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from fennec.catalog import Catalog, Track
from fennec.db import Feedback, Play, Profile

# feedback kind -> weight when building the positive / negative taste vectors
SIGNAL_WEIGHTS = {"like": 1.0, "complete": 0.5, "skip": -0.35, "dislike": -1.0}

# onboarding moods -> target raw audio features (missing dims fall back to the catalog mean)
MOOD_TARGETS: dict[str, dict[str, float]] = {
    "happy": {"valence": 0.85, "energy": 0.7, "danceability": 0.7},
    "sad": {"valence": 0.2, "energy": 0.35, "acousticness": 0.55},
    "energetic": {"energy": 0.9, "danceability": 0.7, "tempo": 128.0, "loudness": -5.0},
    "calm": {"energy": 0.25, "acousticness": 0.7, "valence": 0.5, "loudness": -14.0},
    "dark": {"valence": 0.15, "energy": 0.65, "acousticness": 0.1},
    "focus": {"instrumentalness": 0.75, "energy": 0.4, "speechiness": 0.04, "valence": 0.45},
    "party": {"danceability": 0.85, "energy": 0.85, "valence": 0.75, "tempo": 122.0},
    "romantic": {"valence": 0.55, "acousticness": 0.5, "energy": 0.35, "danceability": 0.5},
    "nostalgic": {"acousticness": 0.5, "valence": 0.45, "energy": 0.45},
    "angry": {"energy": 0.95, "valence": 0.2, "loudness": -4.0, "speechiness": 0.1},
}

W_SIM, W_NEG, W_FAM, W_ERA, W_POP, W_RAND = 1.0, 0.6, 0.5, 0.25, 0.3, 0.15
MIN_POOL = 3  # a filter set must leave at least max(queue size, this) tracks or it gets relaxed


@dataclass
class TasteProfile:
    positive: np.ndarray | None = None
    negative: np.ndarray | None = None
    family_weights: dict[str, float] = field(default_factory=dict)
    decades: list[int] = field(default_factory=list)
    liked_ids: list[str] = field(default_factory=list)
    disliked_ids: set[str] = field(default_factory=set)
    recent_ids: list[str] = field(default_factory=list)
    signal_count: int = 0

    @property
    def is_cold(self) -> bool:
        return self.positive is None


@dataclass
class Recommendation:
    track: Track
    score: float
    reason: str


@dataclass
class QueueResult:
    items: list[Recommendation]
    applied_filters: list[dict[str, Any]]
    relaxed: bool
    pool_size: int


# --------------------------------------------------------------------------- profile


def build_profile(catalog: Catalog, session: Session, profile: Profile, recent_window: int = 200) -> TasteProfile:
    tp = TasteProfile()
    ob = profile.onboarding or {}

    # explicit + implicit feedback, newest last
    rows = session.execute(
        select(Feedback.track_id, Feedback.kind).where(Feedback.profile_id == profile.id).order_by(Feedback.id)
    ).all()
    latest: dict[str, str] = {}
    for tid, kind in rows:
        latest[tid] = kind  # last verdict wins
    pos_idx, pos_w, neg_idx, neg_w = [], [], [], []
    ordered = list(latest.items())
    n = len(ordered)
    for rank, (tid, kind) in enumerate(ordered):
        i = catalog.id_to_idx.get(tid)
        if i is None:
            continue
        w = SIGNAL_WEIGHTS.get(kind, 0.0)
        recency = 0.5 + 0.5 * (rank + 1) / max(n, 1)  # newer signals count a bit more
        if w > 0:
            pos_idx.append(i)
            pos_w.append(w * recency)
        elif w < 0:
            neg_idx.append(i)
            neg_w.append(-w * recency)
        if kind == "like":
            tp.liked_ids.append(tid)
        if kind == "dislike":
            tp.disliked_ids.add(tid)
    tp.signal_count = len(ordered)

    # onboarding seeds: chosen tracks and moods
    seed_vectors: list[np.ndarray] = []
    for tid in ob.get("seed_track_ids", []):
        i = catalog.id_to_idx.get(tid)
        if i is not None:
            seed_vectors.append(catalog.X[i])
    for mood in ob.get("moods", []):
        target = MOOD_TARGETS.get(str(mood).lower())
        if target:
            v = catalog.vector_from_features(target)
            if v is not None:
                seed_vectors.append(v)

    parts: list[np.ndarray] = []
    weights: list[float] = []
    if pos_idx:
        v = catalog.vector_from_tracks(np.asarray(pos_idx), np.asarray(pos_w))
        if v is not None:
            parts.append(v)
            weights.append(float(min(3.0, 1.0 + 0.25 * len(pos_idx))))  # feedback dominates once it exists
    if seed_vectors:
        v = np.mean(np.stack(seed_vectors), axis=0)
        nrm = float(np.linalg.norm(v))
        if nrm > 0:
            parts.append(v / nrm)
            weights.append(1.0)
    if parts:
        v = np.average(np.stack(parts), axis=0, weights=np.asarray(weights))
        nrm = float(np.linalg.norm(v))
        tp.positive = None if nrm == 0 else (v / nrm).astype("float32")
    if neg_idx:
        tp.negative = catalog.vector_from_tracks(np.asarray(neg_idx), np.asarray(neg_w))

    # family affinity: onboarding picks + families of liked tracks
    fam: dict[str, float] = {f: 1.0 for f in ob.get("families", []) if f in catalog.family_masks}
    for tid in tp.liked_ids[-50:]:
        t = catalog.get(tid)
        if t:
            for f in t.families:
                fam[f] = fam.get(f, 0.0) + 0.5
    if fam:
        mx = max(fam.values())
        tp.family_weights = {k: v / mx for k, v in fam.items()}
    tp.decades = [int(d) for d in ob.get("decades", []) if str(d).isdigit()]

    # recently played, to avoid repeats
    recent = (
        session.execute(select(Play.track_id).where(Play.profile_id == profile.id).order_by(Play.id.desc()).limit(recent_window))
        .scalars()
        .all()
    )
    tp.recent_ids = list(recent)
    return tp


# --------------------------------------------------------------------------- scoring


def score_all(catalog: Catalog, tp: TasteProfile, rng: np.random.Generator) -> np.ndarray:
    n = catalog.size
    score = np.zeros(n, dtype="float32")
    if tp.positive is not None:
        score += W_SIM * catalog.similarity(tp.positive)
    if tp.negative is not None:
        score -= W_NEG * np.clip(catalog.similarity(tp.negative), 0.0, 1.0)
    if tp.family_weights:
        aff = np.full(n, 0.25, dtype="float32")  # tracks without any family get a neutral value
        best = np.zeros(n, dtype="float32")
        for fam, w in tp.family_weights.items():
            m = catalog.family_masks.get(fam)
            if m is not None:
                best = np.maximum(best, m.astype("float32") * w)
        has_any = catalog.has_family
        aff[has_any] = best[has_any]
        score += W_FAM * aff
    if tp.decades:
        dec = (catalog.year // 10) * 10
        score += W_ERA * np.isin(dec, tp.decades).astype("float32")
    score += W_POP * catalog.pop_norm
    if tp.is_cold:
        score += W_POP * catalog.pop_norm  # lean on popularity when we know nothing yet
    score += W_RAND * rng.random(n, dtype="float32")
    return score


def _relax(
    catalog: Catalog, filters: list[dict[str, Any]], allowed: np.ndarray, min_pool: int
) -> tuple[np.ndarray, list[dict[str, Any]], bool]:
    """Apply filters on top of `allowed` (tracks not banned); if the pool cannot fill a queue,
    drop numeric rules from the end, then keep only genre/artist rules, then give up on filters."""

    def pool(fs: list[dict[str, Any]]) -> np.ndarray:
        return catalog.filter_mask(fs) & allowed

    mask = pool(filters)
    if mask.sum() >= min_pool or not filters:
        return mask, filters, False
    keep = list(filters)
    while keep:
        numeric_positions = [i for i, f in enumerate(keep) if f.get("feature") not in ("genre", "family", "artist")]
        if not numeric_positions:
            break
        keep.pop(numeric_positions[-1])
        mask = pool(keep)
        if mask.sum() >= min_pool:
            return mask, keep, True
    if keep:
        mask = pool(keep)
        if mask.sum() > 0:
            return mask, keep, True
    return allowed.copy(), [], True


def build_queue(
    catalog: Catalog,
    tp: TasteProfile,
    filters: list[dict[str, Any]] | None = None,
    size: int = 8,
    max_per_artist: int = 1,
    exclude_ids: set[str] | None = None,
    seed: int | None = None,
) -> QueueResult:
    rng = np.random.default_rng(seed)
    filters = filters or []

    allowed = np.ones(catalog.size, dtype=bool)
    banned = set(tp.disliked_ids) | set(tp.recent_ids) | (exclude_ids or set())
    if banned:
        ban_idx = catalog.indices_for(list(banned))
        if len(ban_idx):
            allowed[ban_idx] = False
    mask, applied, relaxed = _relax(catalog, filters, allowed, min_pool=max(size, MIN_POOL))
    pool_size = int(mask.sum())
    if pool_size == 0:
        return QueueResult([], applied, relaxed, 0)

    score = score_all(catalog, tp, rng)
    score[~mask] = -np.inf
    k = min(pool_size, size * 12)
    cand = np.argpartition(-score, k - 1)[:k]
    cand = cand[np.argsort(-score[cand])]

    picks: list[int] = []
    per_artist: dict[int, int] = {}
    for i in cand:
        a = int(catalog.artist_codes[i])
        if per_artist.get(a, 0) >= max_per_artist:
            continue
        per_artist[a] = per_artist.get(a, 0) + 1
        picks.append(int(i))
        if len(picks) >= size:
            break

    liked_idx = catalog.indices_for(tp.liked_ids[-30:])
    items = [
        Recommendation(track=catalog.track_at(i), score=float(score[i]), reason=_reason(catalog, tp, i, liked_idx, applied))
        for i in picks
    ]
    return QueueResult(items, applied, relaxed, pool_size)


def _reason(catalog: Catalog, tp: TasteProfile, i: int, liked_idx: np.ndarray, filters: list[dict[str, Any]]) -> str:
    if filters:
        return "matches " + describe_filters(filters)
    if len(liked_idx):
        sims = catalog.X[liked_idx] @ catalog.X[i]
        j = int(np.argmax(sims))
        if sims[j] > 0.6:
            liked = catalog.track_at(int(liked_idx[j]))
            return f"sounds like “{liked.name}” by {liked.primary_artist}, which you liked"
    t_fams = catalog.track_at(i).families
    fam_hit = [f for f in t_fams if f in tp.family_weights]
    if fam_hit:
        return f"from your {fam_hit[0]} picks"
    if tp.is_cold:
        return "a popular pick while I learn your taste"
    return "close to your overall taste"


# (feature, direction) -> plain word, so a steering label reads "sad · hip hop · 1990–1999"
FILTER_WORDS: dict[tuple[str, str], str] = {
    ("valence", "<"): "sad",
    ("valence", ">"): "happy",
    ("energy", "<"): "chill",
    ("energy", ">"): "energetic",
    ("tempo", "<"): "slow",
    ("tempo", ">"): "fast",
    ("acousticness", ">"): "acoustic",
    ("acousticness", "<"): "electric",
    ("instrumentalness", ">"): "instrumental",
    ("instrumentalness", "<"): "with vocals",
    ("danceability", ">"): "danceable",
    ("danceability", "<"): "not for dancing",
    ("popularity", ">"): "popular",
    ("popularity", "<"): "underground",
    ("loudness", ">"): "loud",
    ("loudness", "<"): "quiet",
    ("speechiness", ">"): "wordy",
    ("liveness", ">"): "live",
    ("duration_ms", "<"): "short",
    ("duration_ms", ">"): "long",
}


def describe_filters(filters: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for f in filters:
        feat, op, val = str(f.get("feature")), str(f.get("op")), f.get("value")
        direction = "<" if op in ("<", "<=") else ">" if op in (">", ">=") else op
        if feat in ("genre", "family", "artist"):
            parts.append(str(val))
        elif feat == "year" and op == "between" and isinstance(val, list) and len(val) == 2:
            parts.append(f"{int(val[0])}–{int(val[1])}")
        elif feat == "year":
            parts.append(f"{int(float(val))}" if val is not None else "year")
        elif feat == "explicit":
            parts.append("clean" if not val else "explicit")
        elif (feat, direction) in FILTER_WORDS:
            parts.append(FILTER_WORDS[(feat, direction)])
        elif op == "between" and isinstance(val, list) and len(val) == 2:
            parts.append(f"{feat} {val[0]}–{val[1]}")
        else:
            parts.append(f"{feat} {op} {val}")
    return " · ".join(parts) if parts else "anything"
