"""Taste modelling and queue generation.

A listener's taste is a unit vector in the catalog's audio-feature space built from
explicit signals (likes, dislikes), implicit signals (skips weighted by how far they got,
completions) and the onboarding answers. On top of the audio vector the profile carries
genre-family affinity, region / language affinity (from the onboarding picks and what the
listener actually plays), per-artist affinity and short-term artist fatigue. Every candidate
track is scored with additive terms, then a short queue is picked greedily with artist
diversity, near-duplicate suppression and, once the listener is known, one discovery slot.

No term in this file pushes a language down. A region tag is a reason to lift music the
listener asked for, never a reason to sink music they did not: see W_REGION_BONUS.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from caracal.audio import current_space, get_audio_space
from caracal.catalog import Catalog, Track
from caracal.config import get_settings
from caracal.db import Feedback, Play, Profile

# feedback kind -> weight when building the positive / negative taste vectors
SIGNAL_WEIGHTS = {"like": 1.0, "complete": 0.5, "preview_complete": 0.2, "skip": -0.35, "dislike": -1.0}
# same signals on the artist level
ARTIST_SIGNALS = {"like": 1.0, "complete": 0.4, "preview_complete": 0.15, "skip": -0.3, "dislike": -1.0}
# genre-family affinity: a liked track lifts its families, a disliked one pushes them back down, so a
# listener whose taste moves (or who was taught wrong) can steer out of a family instead of being stuck
# in it. The penalty is smaller than the bonus: a couple of bad tracks should not undo a run of likes.
FAM_LIKE, FAM_DISLIKE, FAM_WINDOW = 0.5, 0.35, 50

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

# Onboarding families that imply a language / region preference. Picking "turkish" out of a genre
# list is the listener saying so in their own words, which is why it may lean the order at all; the
# browser locale used to seed this too and no longer does (see build_profile).
FAMILY_REGIONS: dict[str, list[str]] = {"turkish": ["turkish"], "latin": ["latin", "brazilian"]}

W_SIM, W_NEG, W_FAM, W_ERA, W_POP, W_RAND = 1.0, 0.6, 0.5, 0.25, 0.3, 0.15
# How much the space taken from the songs themselves is worth beside the datasets' nine features.
# One standard deviation in the clip space is 0.15 of a point (caracal.audio.SPREAD), against 0.36
# for the nine-feature cosine, so 2.4 would be parity. Held-out neighbours through the whole scorer
# (scripts/eval_taste.py, 1,200 listeners, 20 families): 0.177 on the nine features alone, 0.219
# with both at this weight, chance 0.091. The curve is flat above 3 — 8 buys 0.218 — and a larger
# weight only drowns out popularity, region and artist fatigue, so it stops here.
# Inert since 2026-09-17: caracal.audio.LICENSED_AUDIO is empty, so no space loads and this term adds
# nothing. The weight is kept at its tuned value for the day licensed audio exists, not zeroed.
W_HEARD = 3.0
# Own language: a gentle lift, and nothing at all in the other direction. 85.2 % of the catalog
# (1,867,718 of 2,192,339 rows) carries no region tag and that untagged mass is the anglophone
# mainstream, so a penalty on tagged rows could only ever be a penalty on *every language but
# English* — English was not a language in the model, it was the free default. The penalty was 0.6,
# more than the best card match is worth (text_weight 0.8), so one tag outweighed meaning.
# Behaviour leads the lift: a region the listener only declared is worth W_REGION_DECLARED, and it
# grows to W_REGION_BONUS as their own likes and completions back it (region_evidence). Even the
# earned maximum, 0.25, stays under W_FAM (0.5) and the card match, so it orders songs the listener
# would have been offered anyway instead of deciding which language they are allowed to hear.
W_REGION_BONUS = 0.25
# A declaration with no listening behind it sits under W_RAND's 0.15 of jitter: it breaks ties and
# nothing more. Declaring is cheap and listening is not: of the 5,391 profiles carrying no locale at
# all, exactly one ever played a song, while 36 of the 40 profiles that did play carry one.
W_REGION_DECLARED = 0.1
W_ARTIST, W_FATIGUE, W_COLD_OBSCURE = 0.45, 0.2, 0.5
# Co-listening: songs by the artists ListenBrainz's listeners play beside the artists this listener
# likes (and, for a request that names songs, beside theirs). The rebuilt catalog has no audio to be
# similar to; this is what takes the place of W_SIM there. Off where the catalog has no edges.
# Replaying the play log on the rebuilt catalog (eval_next_item.py, 1,087 first-time songs, 33
# listeners, 2026-10-15): recall@10 in the pool 0.203 at 0, 0.219 at 0.25, 0.236 at 0.5, 0.260 at 1;
# recall@100 of the whole catalog 0.0046, 0.0101, 0.0101, 0.0074; MRR 0.00072, 0.00071, 0.00043,
# 0.00033. Above 0.5 the neighbours crowd the very top. The intervals overlap: the log is thin.
W_COLISTEN = 0.5
# The same at the level of songs (scripts/fetch_similar_recordings.py): the songs ListenBrainz's
# listeners play in the same sessions as the ones this listener liked or finished. Replaying the
# play log (eval_next_item.py, 1,087 first-time songs, edges for the 49,709 records with 10,000
# listeners or more that have any): MRR 0.00033 at 0, 0.00153 at 0.5, 0.00188 at 1, 0.00187 at 2;
# recall@100 of the catalog 0.0083, 0.0101, 0.0110, 0.0156. 1 is W_SIM's weight in the old scorer:
# above it the songs played with a listener's likes could outweigh what they ask for (text_weight
# 0.8), which no replay of a profile without a request can measure.
W_SONGSIM = 1.0
W_TEXT = 0.8  # how much a card matching the listener's words is worth next to audio similarity
W_SOFT = 0.5  # a preference the listener did not ask for in so many words: a lean, not a rule
W_PICK = 1.6  # a song the model read the shortlist and chose; the first pick is worth the most
W_SEED_HIT = 1.2  # a song the request actually named ("Eurovision winners", "the Thriller album")
W_SEED_SIM = 0.9  # and songs that sound like the ones it named ("Şımarık gibi")
# A request that names songs says where its answer lives. For that request their families lead and
# the listener's usual families only break ties, at this share of their weight.
OWN_FAMILIES_BESIDE_SEEDS = 0.3
W_KNOWN = 0.15  # tracks with full metadata (year, popularity, genres) are a safer bet than the long tail
# Tracks without audio features (current chart songs) have nothing to be similar to and a like on them
# teaches the taste vector nothing, yet a cold pop listener does expect this year's hits. A share cap
# keeps them present but never dominant; a score penalty was measured to be a cliff instead (0.05 ->
# 11% of a cold pop queue, 0.10 -> 0%), so the share is capped rather than the score nudged.
NO_AUDIO_SHARE = 0.25
MIN_POOL = 3  # a filter set must leave at least max(queue size, this) tracks or it gets relaxed
DEEP_CANDIDATES = 250  # per queue slot: how far down the ranking a queue looks before it comes back short
FATIGUE_WINDOW = 20  # plays; an artist heard several times recently is rested for a while
EXPLORE_AFTER = 5  # feedback signals before one discovery slot is added to each queue
# The wildcard. Every other slot is the scorer agreeing with itself: of the first-time plays measured on
# 2026-09-12, 79.6 % were songs this recommender had already queued, and the plays that could say
# whether it has learned anybody numbered 11. So once the listener is known, a share of the queues that
# follow them carry one slot the scorer did not choose, drawn uniformly from the plausible songs — its
# WILDCARD_DEPTH best by score, minus what it did pick — and logged with the chance it had and the
# rank the scorer gave it. Songs placed by chance are the one sample of this listener's taste that is
# not the scorer's opinion read back (scripts/eval_wildcard.py). The depth bounds what can be handed
# out: songs within reach of the queue, never the whole catalog. How often: settings.wildcard_rate.
WILDCARD_DEPTH = 300
WILDCARD_REASON = "a wildcard, drawn at random from songs close to your taste"
NEAR_DUPLICATE = 0.985  # cosine above this = sonically the same track, do not queue both


def skip_weight(progress: float | None) -> float:
    """A skip in the first seconds is a strong no; a skip at 90% is almost a completion."""
    if progress is None:
        return SIGNAL_WEIGHTS["skip"]
    p = min(1.0, max(0.0, progress))
    if p >= 0.85:
        return 0.2
    return -0.5 * (1.0 - p)


@dataclass
class TasteProfile:
    positive: np.ndarray | None = None
    negative: np.ndarray | None = None
    # the same taste in the space the previews measured, when enough of the liked songs were heard
    heard_positive: np.ndarray | None = None
    family_weights: dict[str, float] = field(default_factory=dict)
    # the same affinity counted only from the genres a listener is shown, so "from your X picks" never
    # rests on a guess. None: family_weights already rests only on shown genres
    shown_family_weights: dict[str, float] | None = None
    decades: list[int] = field(default_factory=list)
    liked_ids: list[str] = field(default_factory=list)
    disliked_ids: set[str] = field(default_factory=set)
    recent_ids: list[str] = field(default_factory=list)
    signal_count: int = 0
    # region / language preference: tag -> weight in (0, 1]. Only ever a lift; nothing is pushed
    # down, so a listener with no regions here hears every language on equal terms.
    regions: dict[str, float] = field(default_factory=dict)
    allow_all_regions: bool = False  # "world": no per-region share cap either (_region_caps)
    # how much real listening evidence backs each region (likes, completions, seed songs); an
    # onboarding pick alone gives none, so a cold queue mixes in global music until the listener
    # confirms, and the lift stays at W_REGION_DECLARED until then
    region_evidence: dict[str, float] = field(default_factory=dict)
    # artist code -> affinity in [-1, 1]
    artist_affinity: dict[int, float] = field(default_factory=dict)
    recent_artists: Counter[int] = field(default_factory=Counter)
    # catalog row -> weight of the songs this listener liked, finished or picked at onboarding, for
    # the song-level co-listening term
    song_weights: dict[int, float] = field(default_factory=dict)

    @property
    def is_cold(self) -> bool:
        # a catalog without audio gives no taste vector to anyone; the songs liked still tell
        return self.positive is None and not self.song_weights


@dataclass
class Recommendation:
    track: Track
    score: float
    reason: str
    explore: bool = False
    explore_kind: str | None = None  # "discovery" (the scorer's detour) or "wildcard" (drawn at random)
    score_rank: int | None = None  # how many songs in the pool the scorer put above this one
    propensity: float | None = None  # a wildcard's chance of being the one drawn; None for anything chosen


@dataclass
class QueueResult:
    items: list[Recommendation]
    applied_filters: list[dict[str, Any]]
    relaxed: bool
    pool_size: int
    dropped: list[str] = field(default_factory=list)  # what had to give: soft rule names, or "recent"


# --------------------------------------------------------------------------- profile


NEW_REGION_THRESHOLD = 1.0  # one like, or four passive completions, before an unexpected language is welcomed


def merge_region_votes(seeded: dict[str, float], votes: dict[str, float]) -> dict[str, float]:
    """Combine the regions the listener picked at onboarding with what their listening says.

    A seeded region can be strengthened or weakened by votes. A region nobody asked for only
    enters the preference once its votes reach NEW_REGION_THRESHOLD, so two Spanish songs that
    happened to play to the end in an unattended tab do not turn a Turkish listener bilingual.
    """
    out = dict(seeded)
    for r, v in votes.items():
        if r in out:
            out[r] = float(min(1.0, max(0.0, out[r] + v)))
        elif v >= NEW_REGION_THRESHOLD:
            out[r] = float(min(1.0, v - NEW_REGION_THRESHOLD + 0.5))
    return {r: w for r, w in out.items() if w > 0.05}


def build_profile(catalog: Catalog, session: Session, profile: Profile, recent_window: int = 200) -> TasteProfile:
    tp = TasteProfile()
    ob = profile.onboarding or {}

    # explicit + implicit feedback, newest last; the last verdict per track wins
    rows = session.execute(
        select(Feedback.track_id, Feedback.kind, Feedback.progress, Feedback.source)
        .where(Feedback.profile_id == profile.id)
        .order_by(Feedback.id)
    ).all()
    # an explicit verdict (like / dislike) outranks implicit ones (skip / complete) for the same track;
    # among signals of the same class the newest wins
    explicit: dict[str, tuple[str, float | None]] = {}
    implicit: dict[str, tuple[str, float | None]] = {}
    order: dict[str, int] = {}
    for pos, (tid, kind, progress, source) in enumerate(rows):
        if kind == "complete" and source == "preview":
            kind = "preview_complete"  # 30 seconds of not skipping: a nod, not a full listen
        (explicit if kind in ("like", "dislike") else implicit)[tid] = (kind, progress)
        order[tid] = pos
    latest = {tid: explicit.get(tid) or implicit[tid] for tid in order}
    ordered = sorted(latest.items(), key=lambda kv: order[kv[0]])
    n = len(ordered)
    pos_idx, pos_w, neg_idx, neg_w = [], [], [], []
    disliked_order: list[str] = []  # newest last, for the family penalty below
    artist_sum: dict[int, float] = {}
    region_votes: dict[str, float] = {}
    for rank, (tid, (kind, progress)) in enumerate(ordered):
        i = catalog.id_to_idx.get(tid)
        if i is None:
            continue
        w = skip_weight(progress) if kind == "skip" else SIGNAL_WEIGHTS.get(kind, 0.0)
        recency = 0.5 + 0.5 * (rank + 1) / max(n, 1)  # newer signals count a bit more
        if w > 0:
            pos_idx.append(i)
            pos_w.append(w * recency)
        elif w < 0:
            neg_idx.append(i)
            neg_w.append(-w * recency)
        code = int(catalog.artist_codes[i])
        a = w * 0.6 if kind == "skip" else ARTIST_SIGNALS.get(kind, 0.0)
        artist_sum[code] = artist_sum.get(code, 0.0) + a * recency
        region = catalog.region[i]
        if region and w != 0:
            # a like is a clear vote for a language; a passive completion (tab left open) only a quarter of one
            vote = 1.0 if kind == "like" else 0.25 if kind == "complete" else 0.1 if kind == "preview_complete" else -0.7 * abs(w)
            region_votes[region] = region_votes.get(region, 0.0) + vote
        if kind == "like":
            tp.liked_ids.append(tid)
        if kind == "dislike":
            tp.disliked_ids.add(tid)
            disliked_order.append(tid)
    tp.signal_count = n
    tp.artist_affinity = {c: float(np.tanh(s / 2.0)) for c, s in artist_sum.items()}
    for i, w in zip(pos_idx, pos_w, strict=True):
        tp.song_weights[i] = tp.song_weights.get(i, 0.0) + w

    # onboarding seeds: chosen tracks and moods
    seed_vectors: list[np.ndarray] = []
    seed_idx: list[int] = []
    for tid in ob.get("seed_track_ids", []):
        i = catalog.id_to_idx.get(tid)
        if i is not None:
            seed_vectors.append(catalog.X[i])
            seed_idx.append(i)
            tp.song_weights.setdefault(i, 1.0)
            region = catalog.region[i]
            if region:
                region_votes[region] = region_votes.get(region, 0.0) + 1.0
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

    # the same liked songs again, this time in the space taken from the clips. Only the ones that
    # were actually listened to carry a vector, so this is None until the listener has met one.
    space = get_audio_space(session, catalog)
    if space is not None and (pos_idx or seed_idx):
        tp.heard_positive = space.vector_from(
            np.asarray(pos_idx + seed_idx, dtype="int64"),
            np.asarray(pos_w + [1.0] * len(seed_idx), dtype="float32"),
        )

    # family affinity: onboarding picks, lifted by the families of liked tracks and pushed down by
    # the families of disliked ones; a family the listener keeps rejecting falls out altogether
    tp.family_weights, tp.shown_family_weights = family_affinity(catalog, ob.get("families", []), tp.liked_ids, disliked_order)
    tp.decades = [int(d) for d in ob.get("decades", []) if str(d).isdigit()]

    # Region / language: onboarding picks + feedback votes. The browser locale used to seed this and
    # does not any more. It is a guess about a person made from their device, and it fired on nearly
    # every real listener (36 of the 40 profiles that have actually played something carry a locale),
    # so the whole population was being sorted by language before anyone heard a note — while the
    # tags it steers towards are tiny (Turkish is 7,336 catalog rows, 0.335 %). What the listener
    # plays says the same thing and says it from evidence, so the locale is left to `previews`,
    # where it answers a question it can answer: which store front to ask for a preview.
    regions: dict[str, float] = {}
    for f in ob.get("families", []):
        for r in FAMILY_REGIONS.get(f, []):
            regions[r] = 1.0
    if "world" in ob.get("families", []):
        tp.allow_all_regions = True
    regions = merge_region_votes(regions, region_votes)
    tp.regions = {r: w for r, w in regions.items() if r in catalog.region_masks}
    tp.region_evidence = {r: max(0.0, v) for r, v in region_votes.items() if r in catalog.region_masks}

    # recently played: never repeat, and rest artists heard several times in a row
    recent = (
        session.execute(select(Play.track_id).where(Play.profile_id == profile.id).order_by(Play.id.desc()).limit(recent_window))
        .scalars()
        .all()
    )
    tp.recent_ids = list(recent)
    for tid in tp.recent_ids[:FATIGUE_WINDOW]:
        i = catalog.id_to_idx.get(tid)
        if i is not None:
            tp.recent_artists[int(catalog.artist_codes[i])] += 1
    return tp


def family_affinity(
    catalog: Catalog, onboarding_families: list[str], liked_ids: list[str], disliked_ids: list[str]
) -> tuple[dict[str, float], dict[str, float] | None]:
    """The listener's genre families: onboarding picks, lifted by the families of liked tracks and pushed
    down by the families of disliked ones, scaled so the strongest is 1.

    Every tier counts, at its weight. The scale is taken as if every tier counted fully, so a family known
    only from guesses never climbs above its tier's weight: one like of a weakly guessed rock song makes
    rock 0.4, not 1.0, and never a core family the discovery slot would steer around.

    The second dict is the same affinity from shown genres only, for the reasons that name a family; None
    when no tier file is loaded, because then the first already rests on nothing else.
    """
    lean: dict[str, float] = {f: 1.0 for f in onboarding_families if f in catalog.family_masks}
    full = dict(lean)
    shown = dict(lean)
    tiers = catalog.tiers is not None
    verdicts = [(tid, FAM_LIKE) for tid in liked_ids[-FAM_WINDOW:]]
    verdicts += [(tid, -FAM_DISLIKE) for tid in disliked_ids[-FAM_WINDOW:]]
    for tid, w in verdicts:
        i = catalog.id_to_idx.get(tid)
        if i is None:
            continue
        for f, c in catalog.lean_families_at(i).items():
            lean[f] = lean.get(f, 0.0) + w * c
            full[f] = full.get(f, 0.0) + w
        if tiers:
            for f in catalog.families_at(i):
                shown[f] = shown.get(f, 0.0) + w
    kept = [f for f, v in lean.items() if v > 0.0]
    weights: dict[str, float] = {}
    if kept:
        mx = max(max(full[f], lean[f]) for f in kept)
        weights = {f: lean[f] / mx for f in kept}
    if not tiers:
        return weights, None
    shown = {f: v for f, v in shown.items() if v > 0.0}
    top = max(shown.values(), default=0.0)
    return weights, {f: v / top for f, v in shown.items()}


# --------------------------------------------------------------------------- scoring


def _by_artist(catalog: Catalog, values: dict[int, float]) -> np.ndarray:
    """Expand {artist code -> value} into a per-track array."""
    table = np.zeros(catalog.n_artist_codes, dtype="float32")
    for code, v in values.items():
        if 0 <= code < catalog.n_artist_codes:
            table[code] = v
    return table[catalog.artist_codes]


def soft_bonus(catalog: Catalog, filters: list[dict[str, Any]]) -> np.ndarray | None:
    """Filters marked soft lean the scoring instead of narrowing the pool.

    A genre the model inferred from a request about something else — "ayrılık şarkıları" answered
    with `genre = chill / lo-fi` — is a guess about what would suit, not a condition the listener
    stated. Applied as a filter it hides every breakup song that is not lo-fi; applied as a lean it
    only tilts the order.
    """
    soft = [f for f in filters if f.get("soft") and not f.get("exclude")]
    if not soft:
        return None
    bonus = np.zeros(catalog.size, dtype="float32")
    for f in soft:
        # a family leans each track by its tier: a guessed family tilts the order less than a sourced one
        is_genre = str(f.get("feature", "")).lower() in ("genre", "family")
        fam = catalog.resolve_family(str(f.get("value", ""))) if is_genre else None
        if fam is not None and fam in catalog.family_masks:
            bonus += catalog.family_lean(fam)
        else:
            bonus += catalog.filter_mask([f]).astype("float32")
    return bonus / len(soft)


def score_all(catalog: Catalog, tp: TasteProfile, rng: np.random.Generator, text_scores: np.ndarray | None = None) -> np.ndarray:
    n = catalog.size
    score = np.zeros(n, dtype="float32")
    if tp.positive is not None:
        score += W_SIM * catalog.similarity(tp.positive)
    if tp.negative is not None:
        score -= W_NEG * np.clip(catalog.similarity(tp.negative), 0.0, 1.0)
    if tp.family_weights:
        # each track leans by its tier's weight in the family; a track nobody has labelled gets the neutral
        # 0.25, and one known only by a guess keeps the share of that neutral value its guess does not cover
        known = catalog.lean_known
        best = np.zeros(n, dtype="float32")
        for fam, w in tp.family_weights.items():
            if fam in catalog.family_masks:
                best = np.maximum(best, catalog.family_lean(fam) * w)
        score += W_FAM * (0.25 * (1 - known) + best)
    if tp.decades:
        dec = (catalog.year // 10) * 10
        score += W_ERA * np.isin(dec, tp.decades).astype("float32")

    # region / language: lift the regions this listener asked for or has shown they want, and leave
    # every other language exactly where it was. A track with no region tag is not "the default" and
    # a track with one is not a risk, so neither is priced: the term is >= 0 everywhere.
    if tp.regions:
        reg = np.zeros(n, dtype="float32")
        for r, w in tp.regions.items():
            m = catalog.region_masks.get(r)
            if m is not None:
                # one like (NEW_REGION_THRESHOLD), or four passive completions, turns a declared
                # region into an earned one; region tags are disjoint, so a plain assignment is safe
                earned = min(1.0, tp.region_evidence.get(r, 0.0) / NEW_REGION_THRESHOLD)
                reg[m] = w * (W_REGION_DECLARED + (W_REGION_BONUS - W_REGION_DECLARED) * earned)
        score += reg

    if tp.artist_affinity:
        score += W_ARTIST * _by_artist(catalog, tp.artist_affinity)
        near = catalog.colisten(tp.artist_affinity)
        if near is not None:
            score += W_COLISTEN * near
    if tp.song_weights:
        played_with = catalog.similar_songs(tp.song_weights)
        if played_with is not None:
            score += W_SONGSIM * played_with
    if tp.recent_artists:
        fatigue = {c: float(min(3, k)) for c, k in tp.recent_artists.items()}
        score -= W_FATIGUE * _by_artist(catalog, fatigue)

    if tp.heard_positive is not None:
        heard = current_space()
        if heard is not None:
            score += W_HEARD * heard.scores(tp.heard_positive)
    if text_scores is not None:
        # a card the listener's words actually match; cards below the floor are silence, not dislike
        score += get_settings().text_weight * text_scores
    # Popularity is read only where somebody measured it. 87.3 % of the catalog (1,913,184 rows) sits
    # at popularity 0, and all 1,909,475 pop_known-False rows are inside that number: their 0 means
    # "never measured", not "nobody listens". Unmasked, the two were scored identically, and the
    # verdict was the largest single thing in the scorer — a cold listener started an unmeasured song
    # 1.1 points behind a popularity-100 one (0.3 + 0.3 reward, 0.5 obscurity penalty) when the best
    # card match in the system is worth 0.8. filter_mask already guards popularity rules with
    # pop_known; this is the same rule for the score. Unmeasured rows take exactly 0 here: no reward,
    # no penalty. (Masking pop_norm is a no-op while every such row is 0, and keeps it one if a
    # future source carries a popularity it has not verified.)
    pop = np.where(catalog.pop_known, catalog.pop_norm, 0.0).astype("float32")
    score += W_POP * pop
    # not a popularity term: `known` is metadata completeness (year > 0 and a genre), so it stays
    score += W_KNOWN * catalog.known.astype("float32")
    if tp.is_cold:
        score += W_POP * pop  # lean on popularity when we know nothing yet
        score -= W_COLD_OBSCURE * (catalog.pop_known & (catalog.popularity < 30)).astype("float32")
    score += W_RAND * rng.random(n, dtype="float32")
    return score


HARD_FEATURES = {"genre", "family", "artist", "year", "explicit", "language"}


def _relax(
    catalog: Catalog,
    filters: list[dict[str, Any]],
    allowed: np.ndarray,
    allowed_if_short: np.ndarray,
    min_pool: int,
) -> tuple[np.ndarray, list[dict[str, Any]], list[str]]:
    """Apply filters on top of `allowed`. Hard rules (genre, artist, year, explicit, language) are
    never dropped: whoever asked for the fifties gets the fifties, or fewer tracks. Only soft rules,
    the audio proxies a mood word turns into, are dropped, last first, and only while the pool cannot
    fill a queue; after that, recently played tracks are let back in (`allowed_if_short`) before the
    queue is allowed to come back short. Returns the mask, the rules still applied and what was
    given up, by name, so the listener can be told."""

    def pool(fs: list[dict[str, Any]], ok: np.ndarray) -> np.ndarray:
        return catalog.filter_mask([f for f in fs if not f.get("soft")]) & ok

    keep = list(filters)
    dropped: list[str] = []
    mask = pool(keep, allowed)
    while mask.sum() < min_pool:
        soft = [
            i
            for i, f in enumerate(keep)
            if not f.get("exclude") and (str(f.get("feature")) not in HARD_FEATURES or f.get("soft"))
        ]
        if not soft:
            break
        dropped.append(str(keep.pop(soft[-1]).get("feature")))
        mask = pool(keep, allowed)
    if mask.sum() < min_pool:
        wider = pool(keep, allowed_if_short)
        if wider.sum() > mask.sum():
            dropped.append("recent")
            mask = wider
    return mask, keep, dropped


def build_queue(
    catalog: Catalog,
    tp: TasteProfile,
    filters: list[dict[str, Any]] | None = None,
    size: int = 8,
    max_per_artist: int = 1,
    exclude_ids: set[str] | None = None,
    seed: int | None = None,
    text_scores: np.ndarray | None = None,
    seed_rows: np.ndarray | None = None,
    picked_rows: np.ndarray | None = None,
    wildcard_rate: float = 0.0,  # chance this queue carries a wildcard; off unless the caller logs the queue
) -> QueueResult:
    rng = np.random.default_rng(seed)
    filters = filters or []

    def without(ids: set[str]) -> np.ndarray:
        ok = np.ones(catalog.size, dtype=bool)
        if ids:
            idx = catalog.indices_for(list(ids))
            if len(idx):
                ok[idx] = False
        return ok

    banned = set(tp.disliked_ids) | (exclude_ids or set())  # these never come back
    mask, applied, dropped = _relax(
        catalog, filters, without(banned | set(tp.recent_ids)), without(banned), min_pool=max(size, MIN_POOL)
    )
    relaxed = bool(dropped)
    pool_size = int(mask.sum())
    if pool_size == 0:
        return QueueResult([], applied, relaxed, 0, dropped)
    if any(str(f.get("feature")) == "artist" and not f.get("exclude") for f in applied):
        # asking *for* an artist lifts the one-per-artist rule; asking to keep one *out* does not,
        # or "rock ama Nirvana olmasın" comes back as four songs by Queen
        max_per_artist = size
    elif pool_size <= size * 20:
        distinct = int(np.unique(catalog.artist_codes[mask]).size)
        if distinct < size:  # a narrow request: fill the queue rather than stop at one track per artist
            max_per_artist = max(max_per_artist, -(-size // max(1, distinct)))

    listener = tp
    named = seed_rows is not None and len(seed_rows) > 0
    named_regions: set[str] = set()
    if named:
        tp = lean_on_seeds(catalog, tp, seed_rows)
        named_regions = {str(catalog.region[i]) for i in seed_rows} - {""}
    score = score_all(catalog, tp, rng, text_scores)
    lean = soft_bonus(catalog, applied)
    if lean is not None:
        score += W_SOFT * lean
    if picked_rows is not None and len(picked_rows):
        # the model read the shortlist in order; the further down its list, the less it is worth
        score[picked_rows] += W_PICK * np.linspace(1.0, 0.4, len(picked_rows), dtype="float32")
    if seed_rows is not None and len(seed_rows):
        # the songs a request named are answers in their own right ("Eurovision winners"), and they
        # are also the shape of the answer ("Şımarık gibi"), so both the songs and their neighbours lift
        vector = catalog.vector_from_tracks(seed_rows)
        if vector is not None:
            score += W_SEED_SIM * (catalog.X @ vector)
        # and what is played beside them, where there is no audio to compare: the songs played in the
        # same sessions or the artists played beside theirs, whichever says more (both say the same
        # thing, and together they would lift a neighbour above the song the request named)
        lifts = [
            x
            for x in (
                catalog.colisten({int(catalog.artist_codes[i]): 1.0 for i in seed_rows}),
                catalog.similar_songs({int(i): 1.0 for i in seed_rows}),
            )
            if x is not None
        ]
        if lifts:
            score += W_SEED_SIM * np.maximum.reduce(lifts)
        score[seed_rows] += W_SEED_HIT
    score[~mask] = -np.inf
    k = min(pool_size, size * 12)
    cand = np.argpartition(-score, k - 1)[:k]
    cand = cand[np.argsort(-score[cand])]

    picks: list[int] = []
    songs: set[int] = set()  # catalog.song codes taken: a song's other versions and namesakes stay out
    per_artist: dict[int, int] = {}
    per_region: dict[str, int] = {}
    # a region the request itself named is not rationed: "Sagopa Kajmer gibi" may be all Turkish
    region_caps = {r: cap for r, cap in _region_caps(tp, size).items() if r not in named_regions}
    # a share of songs without audio, where some have it; in a catalog where none has (the rebuilt
    # one) the cap would hold every queue to two songs
    no_audio_cap = max(1, int(np.ceil(size * NO_AUDIO_SHARE))) if catalog.X.shape[1] else size
    no_audio = 0

    def take(candidates: np.ndarray, respect_quota: bool) -> None:
        nonlocal no_audio
        for i in candidates:
            if len(picks) >= size:
                return
            i = int(i)
            if i in picks:
                continue
            a = int(catalog.artist_codes[i])
            if per_artist.get(a, 0) >= max_per_artist:
                continue
            region = str(catalog.region[i])
            if respect_quota and region and per_region.get(region, 0) >= region_caps.get(region, size):
                continue
            featureless = not bool(catalog.has_features[i])
            if respect_quota and featureless and no_audio >= no_audio_cap:
                continue
            if picks and float(np.max(catalog.X[picks] @ catalog.X[i])) > NEAR_DUPLICATE:
                continue
            if catalog.song is not None and int(catalog.song[i]) in songs:
                continue  # "Breathe" and "Breathe (in the Air)", a take and its live version
            per_artist[a] = per_artist.get(a, 0) + 1
            if catalog.song is not None:
                songs.add(int(catalog.song[i]))
            if region:
                per_region[region] = per_region.get(region, 0) + 1
            no_audio += featureless
            picks.append(i)

    take(cand, True)
    if len(picks) < size and region_caps:
        # the top candidates were dominated by a region that hit its quota: look past them for the rest
        full = [r for r, cap in region_caps.items() if per_region.get(r, 0) >= cap and r in catalog.region_masks]
        if full:
            rest = mask.copy()
            for r in full:
                rest &= ~catalog.region_masks[r]
            if rest.any():
                s2 = np.where(rest, score, -np.inf)
                k2 = min(int(rest.sum()), size * 12)
                cand2 = np.argpartition(-s2, k2 - 1)[:k2]
                take(cand2[np.argsort(-s2[cand2])], True)
    if len(picks) < size:
        take(cand, False)  # give up on the quotas rather than hand back a short queue
    if len(picks) < size and pool_size > k:
        # the best candidates were one artist's: a listener who likes Radiohead, in a catalog that keeps
        # every version of their songs, had all of the first k and a queue of one. Look further down.
        deep_k = min(pool_size, size * DEEP_CANDIDATES)
        deep = np.argpartition(-score, deep_k - 1)[:deep_k]
        take(deep[np.argsort(-score[deep])], False)

    # a detour is for a queue that follows the listener, not for one that answers what they just asked,
    # and a queue gets one detour at most: the wildcard when the draw says so, the scorer's otherwise
    following = not filters and not named
    wildcard_idx: int | None = None
    propensity: float | None = None
    # wildcard_rate is tested first so a queue that cannot carry one never touches rng (and a seeded queue
    # built without it comes out exactly as it did before it existed)
    known = tp.signal_count >= EXPLORE_AFTER
    if following and known and len(picks) >= 3 and wildcard_rate > 0 and rng.random() < wildcard_rate:
        drawn = _wildcard_pick(catalog, score, mask, picks, per_artist, rng)
        if drawn is not None:
            wildcard_idx, propensity = drawn
            picks[-1] = wildcard_idx  # the weakest regular pick makes room, as it does for the detour
    explore_idx = None
    if wildcard_idx is None and following:
        explore_idx = _discovery_pick(catalog, tp, score, mask, picks, per_artist)
        if explore_idx is not None and len(picks) >= 3:
            picks[-1] = explore_idx  # the weakest regular pick makes room for the detour

    liked_idx = catalog.indices_for(tp.liked_ids[-30:])
    items = [
        Recommendation(
            track=catalog.track_at(i),
            score=float(score[i]),
            reason=WILDCARD_REASON
            if i == wildcard_idx
            else _reason(catalog, listener, i, liked_idx, applied, explore=i == explore_idx, seeds=seed_rows if named else None),
            explore=i == explore_idx or i == wildcard_idx,
            explore_kind="wildcard" if i == wildcard_idx else "discovery" if i == explore_idx else None,
            score_rank=int(np.count_nonzero(score > score[i])),
            propensity=propensity if i == wildcard_idx else None,
        )
        for i in picks
    ]
    return QueueResult(items, applied, relaxed, pool_size, dropped)


REGION_QUOTA_BASE = 0.6  # share of a queue one region may take before the listener confirms it


def _region_caps(tp: TasteProfile, size: int) -> dict[str, int]:
    """Per-region slot limits: 60 % of the queue on an onboarding pick alone, rising to the full
    queue as likes and completions in that region accumulate.

    This is the one place a region still bounds a queue, and it is a share, not a score: it keeps a
    declared language from filling every slot before the listener has confirmed they want it, and it
    opens all the way once they have. The seed is the declaration plus region_evidence — never the
    browser locale, which no longer reaches this profile at all."""
    if tp.allow_all_regions:
        return {}
    caps: dict[str, int] = {}
    for r in tp.regions:
        share = min(1.0, REGION_QUOTA_BASE + 0.2 * tp.region_evidence.get(r, 0.0))
        caps[r] = max(1, int(round(size * share)))
    return caps


def _wildcard_pick(
    catalog: Catalog,
    score: np.ndarray,
    mask: np.ndarray,
    picks: list[int],
    per_artist: dict[int, int],
    rng: np.random.Generator,
) -> tuple[int, float] | None:
    """One song drawn uniformly from the WILDCARD_DEPTH best-scored ones the queue did not pick, and the
    chance it had of being the one.

    The candidates are sorted before the draw: argpartition's order is an implementation detail, and the
    same state must draw the same song or the logged chance describes a different lottery."""
    k = min(int(mask.sum()), WILDCARD_DEPTH)
    if k <= 0:
        return None
    top = np.argpartition(-score, k - 1)[:k]
    taken = set(picks)
    used = {code for code, n in per_artist.items() if n > 0}
    songs = {int(catalog.song[p]) for p in picks} if catalog.song is not None else set()
    eligible = sorted(
        int(i)
        for i in top
        if np.isfinite(score[i])
        and int(i) not in taken
        and int(catalog.artist_codes[i]) not in used
        and (catalog.song is None or int(catalog.song[i]) not in songs)
    )
    if not eligible:
        return None
    return eligible[int(rng.integers(len(eligible)))], 1.0 / len(eligible)


def _discovery_pick(
    catalog: Catalog, tp: TasteProfile, score: np.ndarray, mask: np.ndarray, picks: list[int], per_artist: dict[int, int]
) -> int | None:
    """Once we know the listener, one slot per queue goes to the best-scored track outside their
    core families, so the taste model keeps getting evidence beyond what it already believes."""
    if tp.signal_count < EXPLORE_AFTER or not tp.family_weights:
        return None
    core = [f for f, w in tp.family_weights.items() if w >= 0.5 and f in catalog.family_masks]
    if not core:
        return None
    # "outside your usual genres" is said of the detour, so it is drawn only from songs whose genre is sourced
    pool = mask & catalog.has_sourced_family
    for f in core:
        pool &= ~catalog.family_masks[f]
    for i in picks:
        pool[i] = False
    used = [code for code, k in per_artist.items() if k > 0]
    if used:
        pool &= ~np.isin(catalog.artist_codes, used)
    if catalog.song is not None and picks:
        pool &= ~np.isin(catalog.song, catalog.song[picks])
    if not pool.any():
        return None
    local = np.where(pool, score, -np.inf)
    i = int(np.argmax(local))
    return i if np.isfinite(local[i]) else None


# Said of a song the request itself named. It is about that request, so it stops being true once another one
# replaces it, and a set put aside does not carry it into a later visit.
SEED_HIT_REASON = "one of the songs your request points to"


def _reason(
    catalog: Catalog,
    tp: TasteProfile,
    i: int,
    liked_idx: np.ndarray,
    filters: list[dict[str, Any]],
    explore: bool = False,
    seeds: np.ndarray | None = None,
) -> str:
    """Why this song, for this listener, in this queue.

    The rule the listener asked for is the *least* interesting true thing to say, because it is the
    same sentence for every song in the queue: ask for "turkish and fast" and all eight slots read
    "matches turkish, fast", and the one claim this app is built on — that it can say why it chose
    each record — collapses into a single line repeated eight times. So the song-specific reasons
    are tried first and the request is added to them, not printed instead of them.
    """
    if explore:
        return "a small detour to see what else you like"
    if seeds is not None and i in seeds:
        return SEED_HIT_REASON
    # beside a request that named songs, "from your pop picks" is a weaker truth than which of them it goes with
    own = _own_reason(catalog, tp, i, liked_idx, by_family=seeds is None)
    if own:
        return own
    if seeds is not None:
        return _seed_reason(catalog, i, seeds)
    claimed = _claimable(catalog, i, filters)
    if claimed:
        return "matches " + describe_filters(claimed)
    if tp.is_cold:
        return "a popular pick while I learn your taste"
    return "close to your overall taste"


def lean_on_seeds(catalog: Catalog, tp: TasteProfile, seed_rows: np.ndarray) -> TasteProfile:
    """The taste to score a request that named songs with: their language and their kind of music first.

    Asked for "Sagopa Kajmer gibi" by a listener who onboarded on pop and rock, the queue came back
    as the named song and seven by Toto and Dua Lipa: every Turkish song carried a -0.6 push-back for
    being regional music this listener had not asked for, more than the best card match is worth, and
    the family lift went to pop and rock rather than the rap just named. That push-back is gone — no
    language is priced any more — but naming a song is still interest in its region and its kind, so
    the seeds' regions count as the listener's own here (which also exempts them from the share cap
    in build_queue) and their families lead, with the listener's families kept only to break ties.
    """
    regions = dict(tp.regions)
    # Naming a song is evidence, not just a declaration: without this the lift stays at
    # W_REGION_DECLARED (0.1), under W_RAND's 0.15 of jitter, and "Sagopa Kajmer gibi" came back
    # 30.9 % Turkish against 100 % before -- Ozuna, Bad Bunny, DaBaby -- the same failure this
    # function was written to fix, with different names. Measured 2026-09-12.
    evidence = dict(tp.region_evidence)
    seed_families: dict[str, float] = {}
    for i in seed_rows:
        region = str(catalog.region[i])
        if region in catalog.region_masks:
            regions[region] = 1.0
            evidence[region] = max(evidence.get(region, 0.0), 1.0)
        for f, c in catalog.lean_families_at(int(i)).items():
            if f in catalog.family_masks:
                seed_families[f] = max(seed_families.get(f, 0.0), c)
    if not seed_families:  # songs nobody has labelled at any tier say nothing about kind: keep the listener's
        return replace(tp, regions=regions, region_evidence=evidence)
    # decided by tier, not by weight: a seed with a sourced or strong family (every seed with a family when no
    # tier file is loaded) leads, whatever the weights are tuned to
    if catalog.has_family[np.asarray(seed_rows, dtype="int64")].any():
        families = dict(seed_families)
        for f, w in tp.family_weights.items():
            families.setdefault(f, OWN_FAMILIES_BESIDE_SEEDS * w)
    else:
        # every family the seeds carry is a weak guess: not enough to push the listener's own families
        # down, so they keep their weight and the guess only adds its lean beside them
        families = dict(tp.family_weights)
        for f, c in seed_families.items():
            families[f] = max(families.get(f, 0.0), c)
    return replace(tp, regions=regions, family_weights=families)


def _seed_reason(catalog: Catalog, i: int, seeds: np.ndarray) -> str:
    """Which of the songs the request named this one was chosen to go with: the nearest of them."""
    j = int(seeds[int(np.argmax(catalog.X[seeds] @ catalog.X[i]))])
    seed = catalog.track_at(j)
    return f"picked to go with “{seed.name}” by {seed.primary_artist}"


def _own_reason(catalog: Catalog, tp: TasteProfile, i: int, liked_idx: np.ndarray, by_family: bool = True) -> str | None:
    """What is true about *this* song and this listener, or None when nothing is."""
    code = int(catalog.artist_codes[i])
    if tp.artist_affinity.get(code, 0.0) >= 0.45:
        return f"more from {catalog.track_at(i).primary_artist}, whom you liked"
    if len(liked_idx):
        sims = catalog.X[liked_idx] @ catalog.X[i]
        j = int(np.argmax(sims))
        if sims[j] > 0.6:
            liked = catalog.track_at(int(liked_idx[j]))
            return f"sounds like “{liked.name}” by {liked.primary_artist}, which you liked"
    if not by_family:
        return None
    t_fams = catalog.families_at(i)
    # the listener's families as their shown genres have it, so the claim never rests on a guess
    weights = tp.family_weights if tp.shown_family_weights is None else tp.shown_family_weights
    fam_hit = [f for f in t_fams if f in weights]
    if fam_hit:
        return f"from your {fam_hit[0]} picks"
    return None


def _claimable(catalog: Catalog, i: int, filters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rules "matches …" may name for track `i`.

    With a tier file loaded a song can be in a genre queue on the strength of a guess or of a store label
    it is not shown with, and a reason naming that genre would be a claim resting on it; so a genre rule
    is named only when the song's shown families hold it, or, for a genre phrase, when the song's own
    genre text does. Without a tier file every rule is named, as it always was.
    """
    if catalog.tiers is None:
        return filters
    shown = set(catalog.families_at(i))
    kept: list[dict[str, Any]] = []
    for f in filters:
        if not f.get("exclude") and str(f.get("feature", "")).lower() in ("genre", "family"):
            value = str(f.get("value", ""))
            fam = catalog.resolve_family(value)
            if (fam not in shown) if fam is not None else not catalog.genre_mask(value)[i]:
                continue
        kept.append(f)
    return kept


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
        if f.get("exclude"):
            parts.append(f"no {val}" if feat in ("genre", "family", "artist") else f"no {feat}")
            continue
        direction = "<" if op in ("<", "<=") else ">" if op in (">", ">=") else op
        if feat in ("genre", "family", "artist"):
            parts.append(str(val))
        elif feat == "year" and op == "between" and isinstance(val, list) and len(val) == 2:
            parts.append(f"{int(val[0])}–{int(val[1])}" if int(val[0]) != int(val[1]) else f"{int(val[0])}")
        elif feat == "year":
            try:
                parts.append(f"{int(float(val))}")
            except (TypeError, ValueError):  # a label is not worth failing a request over
                parts.append(str(val) if val is not None else "year")
        elif feat == "explicit":
            parts.append("clean" if not val else "explicit")
        elif (feat, direction) in FILTER_WORDS:
            parts.append(FILTER_WORDS[(feat, direction)])
        elif op == "between" and isinstance(val, list) and len(val) == 2:
            parts.append(f"{feat} {val[0]}–{val[1]}")
        else:
            parts.append(f"{feat} {op} {val}")
    return " · ".join(parts) if parts else "anything"
