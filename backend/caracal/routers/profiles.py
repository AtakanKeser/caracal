"""Listener profiles: onboarding, feedback, play history and queue generation."""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import NamedTuple

import numpy as np
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from caracal.catalog import Catalog
from caracal.config import get_settings
from caracal.db import FEEDBACK_KINDS, Feedback, Play, Profile, Recommendation, as_utc, utcnow
from caracal.deps import CatalogDep, ProfileDep, SessionDep
from caracal.recommender import SEED_HIT_REASON, build_profile, build_queue, describe_filters
from caracal.schemas import (
    FeedbackIn,
    HeldIn,
    HeldPlayIn,
    HeldSet,
    HistoryItem,
    OnboardingIn,
    PlanOut,
    PlayIn,
    PlayUpdate,
    ProfileCreate,
    ProfileOut,
    ProfileStats,
    ProfileUpdate,
    QueueItemOut,
    QueueOut,
    QueueRequest,
    TrackOut,
)

router = APIRouter(prefix="/profiles", tags=["profiles"])


def plan_out(profile: Profile) -> PlanOut:
    settings = get_settings()
    if profile.plan == "pro":
        return PlanOut(name="pro", llm_limit_per_day=None, llm_remaining_today=None)
    limit = settings.free_llm_commands_per_day
    used = profile.llm_used if profile.llm_day == _today() else 0
    return PlanOut(name=profile.plan or "free", llm_limit_per_day=limit, llm_remaining_today=max(0, limit - used))


def _today() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).strftime("%Y-%m-%d")


def llm_budget_left(profile: Profile) -> int | None:
    """Commands the profile may still send to the LLM today; None = unlimited."""
    if profile.plan == "pro":
        return None
    used = profile.llm_used if profile.llm_day == _today() else 0
    return max(0, get_settings().free_llm_commands_per_day - used)


def charge_llm_use(profile: Profile) -> None:
    today = _today()
    if profile.llm_day != today:
        profile.llm_day, profile.llm_used = today, 0
    profile.llm_used = (profile.llm_used or 0) + 1


# A visit is over once this long has passed with nothing played. Shorter and a listener who makes
# lunch comes back to a "welcome back"; longer and two evenings in one day read as one visit.
VISIT_GAP = timedelta(minutes=45)


def touch_visit(profile: Profile) -> None:
    """Mark the listener as here now, and remember where the previous visit ended.

    Everything a design can honestly say about coming back is computed from these two stamps: how
    long they were away, and what happened in the session before this one rather than in this one.
    """
    now = utcnow()
    last = profile.last_seen_at
    if last is not None and now - as_utc(last) > VISIT_GAP:
        profile.previous_seen_at = last
    profile.last_seen_at = now


def mark_active(profile: Profile) -> None:
    """Any sign the listener is here. A visit starts at the first one after VISIT_GAP of quiet."""
    now = utcnow()
    if profile.active_at is None or now - as_utc(profile.active_at) > VISIT_GAP:
        profile.visit_started_at = now
    profile.active_at = now


def _since_stats(profile: Profile, session: Session) -> dict:
    """What happened before the gap the listener has just come back across."""
    edge = profile.previous_seen_at
    if edge is None:
        return {"plays_since": 0, "likes_since": 0, "new_artists_since": 0, "away_seconds": None}
    edge_utc = as_utc(edge)
    since = select(Play.track_id).where(Play.profile_id == profile.id, Play.started_at >= edge_utc)
    plays = session.execute(since).scalars().all()
    likes = (
        session.scalar(
            select(func.count()).where(
                Feedback.profile_id == profile.id, Feedback.kind == "like", Feedback.created_at >= edge_utc
            )
        )
        or 0
    )
    earlier = select(Play.track_id).where(Play.profile_id == profile.id, Play.started_at < edge_utc)
    before = set(session.execute(earlier).scalars().all())
    away = None
    if profile.last_seen_at is not None:
        away = max(0.0, (as_utc(profile.last_seen_at) - edge_utc).total_seconds())
    return {
        "plays_since": len(plays),
        "likes_since": int(likes),
        "new_artists_since": len(set(plays) - before),
        "away_seconds": away,
    }


# the most songs a set put aside can hold
HELD_MAX = 50


def held_out(profile: Profile) -> HeldSet | None:
    """The set put aside, and whether it was genuinely waiting.

    Waiting means put aside before this visit began and not played since, which only the server can
    vouch for: a browser can always claim a set it made a minute ago was there all along.
    """
    ids = list((profile.held or {}).get("track_ids") or [])[:HELD_MAX]
    if not ids or profile.held_at is None:
        return None
    made = as_utc(profile.held_at)
    start = as_utc(profile.visit_started_at) if profile.visit_started_at else None
    played = as_utc(profile.held_played_at) if profile.held_played_at else None
    return HeldSet(
        track_ids=ids,
        note=profile.held.get("note"),
        context=profile.held.get("context"),
        made_at=made,
        played_at=played,
        waiting=start is not None and made < start and played is None,
    )


def profile_out(profile: Profile, session: Session) -> ProfileOut:
    likes = session.scalar(select(func.count()).where(Feedback.profile_id == profile.id, Feedback.kind == "like")) or 0
    dislikes = session.scalar(select(func.count()).where(Feedback.profile_id == profile.id, Feedback.kind == "dislike")) or 0
    plays = session.scalar(select(func.count()).where(Play.profile_id == profile.id)) or 0
    return ProfileOut(
        id=profile.id,
        name=profile.name,
        created_at=as_utc(profile.created_at),
        locale=profile.locale,
        onboarding=profile.onboarding,
        active_filters=profile.active_filters,
        active_label=profile.active_label,
        held=held_out(profile),
        stats=ProfileStats(
            likes=likes,
            dislikes=dislikes,
            plays=plays,
            last_seen_at=as_utc(profile.last_seen_at) if profile.last_seen_at else None,
            previous_seen_at=as_utc(profile.previous_seen_at) if profile.previous_seen_at else None,
            active_at=as_utc(profile.active_at) if profile.active_at else None,
            **_since_stats(profile, session),
        ),
        plan=plan_out(profile),
        signed_in=bool(profile.google_sub),
        email=profile.email,
        avatar_url=profile.avatar_url,
    )


def seed_label(catalog: Catalog, profile: Profile) -> str | None:
    """A request that named songs should say so; "Getting to know you" is not what was asked for."""
    rows = catalog.indices_for(profile.active_seeds or [])
    if not len(rows):
        return None
    first = catalog.track_at(int(rows[0]))
    more = f" and {len(rows) - 1} more" if len(rows) > 1 else ""
    return f"{first.name} · {first.primary_artist}{more}"


def text_scores_for(catalog: Catalog, profile: Profile) -> np.ndarray | None:
    """The card-search result stored with the active request, as a score per catalog row."""
    stored = profile.active_text or {}
    ids, scores = stored.get("ids") or [], stored.get("scores") or []
    pairs = [(catalog.id_to_idx[t], s) for t, s in zip(ids, scores, strict=False) if t in catalog.id_to_idx]
    if not pairs:
        return None
    out = np.zeros(catalog.size, dtype="float32")
    out[[i for i, _ in pairs]] = [s for _, s in pairs]
    return out


class QueueLog(NamedTuple):
    """The impressions one queue was logged as: the queue's own id, and a row id per slot, in order."""

    queue_id: str
    ids: list[int]


class Slot(NamedTuple):
    """One slot of a queue as it is logged. The last three matter only for detours and may be left out."""

    track_id: str
    score: float | None
    reason: str
    explore: bool
    explore_kind: str | None = None
    score_rank: int | None = None
    propensity: float | None = None


def record_queue(
    session: Session,
    profile_id: str,
    entries: list[Slot] | list[tuple],
    *,
    source: str,
    label: str | None,
    dropped: list[str] | None,
    catalog_size: int,
) -> QueueLog:
    """Log every slot of a queue as an impression (track id, score, reason, explore) and return the
    queue id together with the row id of each slot.

    The row ids go out with the queue and come back on whatever the listener does with it. Reading
    the outcome back from (profile, track, day) instead, as everything had to until now, is guesswork:
    of the 7,670 feedback rows on hand only 939 (12.2%) match exactly one impression in that window.
    """
    queue_id = secrets.token_hex(8)
    rows = [
        Recommendation(
            profile_id=profile_id,
            queue_id=queue_id,
            position=i,
            track_id=slot.track_id,
            source=source,
            explore=slot.explore,
            explore_kind=slot.explore_kind,
            score_rank=slot.score_rank,
            propensity=slot.propensity,
            score=slot.score,
            reason=(slot.reason or "")[:120] or None,
            label=(label or "")[:200] or None,
            dropped=dropped or None,
            catalog_size=catalog_size,
        )
        for i, slot in enumerate(Slot(*entry) for entry in entries)
    ]
    session.add_all(rows)
    session.commit()  # the insert assigns the ids, and the queue is answered with them
    return QueueLog(queue_id, [row.id for row in rows])


def own_impression(session: Session, profile: Profile, track_id: str, recommendation_id: int | None) -> int | None:
    """The impression id when it is this listener's own, otherwise None.

    Checked rather than trusted, for two separate reasons. The column is a real foreign key, so a
    dangling id fails the insert outright (SQLite raises FOREIGN KEY constraint failed) and would
    cost the listener the like they just gave; and an id belonging to somebody else would file this
    answer against a stranger's queue. The track is checked too: an impression is the offer of one
    song, so a like on a different song is not that offer's outcome and filing it there would teach
    the log a link that never happened. A page still open across "forget my taste" holds ids whose
    rows are gone, which is ordinary rather than hostile — so the signal is kept and only the
    provenance is dropped.
    """
    if recommendation_id is None:
        return None
    where = (
        Recommendation.id == recommendation_id,
        Recommendation.profile_id == profile.id,
        Recommendation.track_id == track_id,
    )
    return session.scalar(select(Recommendation.id).where(*where))


def make_queue(
    catalog: Catalog,
    session: Session,
    profile: Profile,
    size: int,
    exclude: set[str] | None = None,
    source: str = "queue",
    record: bool = True,
) -> QueueOut:
    settings = get_settings()
    tp = build_profile(catalog, session, profile, settings.recent_play_window)
    filters = profile.active_filters or []
    result = build_queue(
        catalog,
        tp,
        filters,
        size=size,
        max_per_artist=settings.max_per_artist_in_queue,
        exclude_ids=exclude,
        text_scores=text_scores_for(catalog, profile),
        seed_rows=catalog.indices_for(profile.active_seeds or []),
        picked_rows=catalog.indices_for(profile.active_picks or []),
        # a set put aside is in front of nobody yet: a random draw there would be a draw nobody saw
        wildcard_rate=settings.wildcard_rate if record else 0.0,
    )
    label = profile.active_label or seed_label(catalog, profile) or ("Your taste" if not tp.is_cold else "Getting to know you")
    items = [
        QueueItemOut(track=TrackOut(**r.track.to_dict()), reason=r.reason, explore=r.explore, explore_kind=r.explore_kind)
        for r in result.items
    ]
    queue_id = None
    if record:  # a queue built to be put aside is in front of nobody yet, so it is not an impression
        log = record_queue(
            session,
            profile.id,
            [Slot(r.track.id, r.score, r.reason, r.explore, r.explore_kind, r.score_rank, r.propensity) for r in result.items],
            source=source,
            label=label,
            dropped=result.dropped,
            catalog_size=catalog.size,
        )
        queue_id = log.queue_id
        for item, rec_id in zip(items, log.ids, strict=True):
            item.recommendation_id = rec_id
    return QueueOut(
        items=items,
        queue_id=queue_id,
        label=label,
        filters=result.applied_filters,
        relaxed=result.relaxed,
        dropped=result.dropped,
        pool_size=result.pool_size,
        cold_start=tp.is_cold,
    )


@router.post("", response_model=ProfileOut, status_code=201)
def create_profile(body: ProfileCreate, session: Session = SessionDep):
    p = Profile(name=body.name.strip() or "Listener", locale=(body.locale or "").strip()[:16] or None)
    session.add(p)
    session.commit()
    return profile_out(p, session)


@router.get("/{profile_id}", response_model=ProfileOut)
def get_profile(profile: Profile = ProfileDep, session: Session = SessionDep):
    """Reading the profile is a listener arriving, so this is where the visit is stamped."""
    touch_visit(profile)
    mark_active(profile)
    out = profile_out(profile, session)
    session.commit()
    return out


@router.put("/{profile_id}/held", response_model=ProfileOut)
def put_held(body: HeldIn, profile: Profile = ProfileDep, session: Session = SessionDep, catalog: Catalog = CatalogDep):
    """Put a set aside for next time. The stamp is the server's, so it cannot be backdated; a set that is
    still waiting is only replaced by a client that showed it."""
    mark_active(profile)
    current = held_out(profile)
    protected = current is not None and current.waiting and any(t in catalog.id_to_idx for t in current.track_ids)
    if protected and (body.replaces is None or as_utc(body.replaces) != current.made_at):
        session.commit()  # the activity still counts
        raise HTTPException(409, "a set put aside earlier is still waiting")
    ids = list(dict.fromkeys(t for t in body.track_ids if t in catalog.id_to_idx))[:HELD_MAX]
    if ids:
        profile.held = {"track_ids": ids, "note": (body.note or "").strip() or None, "context": body.context}
        profile.held_at = utcnow()
    else:
        profile.held, profile.held_at = None, None
    profile.held_played_at = None
    session.commit()
    return profile_out(profile, session)


@router.post("/{profile_id}/held/play", response_model=QueueOut)
def play_held(body: HeldPlayIn, profile: Profile = ProfileDep, session: Session = SessionDep, catalog: Catalog = CatalogDep):
    """Start the set put aside. It is logged as impressions now, when it is shown, and stops counting as waiting."""
    mark_active(profile)
    held = held_out(profile)
    if held is None or as_utc(body.made_at) != held.made_at:
        session.commit()
        raise HTTPException(409, "the set put aside has changed")
    tp = build_profile(catalog, session, profile, get_settings().recent_play_window)
    ctx = held.context or {}
    reasons = ctx.get("reasons") if isinstance(ctx.get("reasons"), dict) else {}
    explore = {t for t in ctx["explore"] if isinstance(t, str)} if isinstance(ctx.get("explore"), list) else set()
    items: list[QueueItemOut] = []
    for tid in dict.fromkeys(held.track_ids):
        track = catalog.get(tid)
        if track is None or tid in tp.disliked_ids:  # gone from the catalog, or disliked since it was put aside
            continue
        stored = reasons.get(tid)
        text = stored.strip()[:120] if isinstance(stored, str) else ""
        # "your request" meant the request of the evening it was put aside, which this one need not share
        reason = text if text and text != SEED_HIT_REASON else "put aside for you"
        items.append(QueueItemOut(track=TrackOut(**track.to_dict()), reason=reason, explore=tid in explore))
    profile.held_played_at = utcnow()  # even with nothing left to play, so it is not offered again
    label = "Put aside for you"
    queue_id = None
    if items:
        log = record_queue(
            session,
            profile.id,
            [(it.track.id, None, it.reason, it.explore) for it in items],
            source="held",
            label=label,
            dropped=None,
            catalog_size=catalog.size,
        )
        queue_id = log.queue_id
        for item, rec_id in zip(items, log.ids, strict=True):
            item.recommendation_id = rec_id
    session.commit()
    return QueueOut(
        items=items, queue_id=queue_id, label=label, filters=[], relaxed=False, dropped=[], pool_size=len(items), cold_start=False
    )


@router.patch("/{profile_id}", response_model=ProfileOut)
def update_profile(body: ProfileUpdate, profile: Profile = ProfileDep, session: Session = SessionDep):
    if body.name is not None and body.name.strip():
        profile.name = body.name.strip()[:80]
    if body.locale is not None and body.locale.strip():
        profile.locale = body.locale.strip()[:16]
    session.commit()
    return profile_out(profile, session)


@router.put("/{profile_id}/onboarding", response_model=ProfileOut)
def set_onboarding(
    body: OnboardingIn, profile: Profile = ProfileDep, session: Session = SessionDep, catalog: Catalog = CatalogDep
):
    families = [f for f in body.families if f in catalog.family_masks]
    seeds = [t for t in body.seed_track_ids if t in catalog.id_to_idx]
    profile.onboarding = {
        "families": families,
        "decades": [int(d) for d in body.decades if 1900 <= int(d) <= 2030],
        "moods": [m.lower() for m in body.moods],
        "seed_track_ids": seeds,
    }
    if body.name:
        profile.name = body.name.strip()[:80] or profile.name
    if body.locale:
        profile.locale = body.locale.strip()[:16] or profile.locale
    session.commit()
    return profile_out(profile, session)


@router.post("/{profile_id}/queue", response_model=QueueOut)
def queue(body: QueueRequest, profile: Profile = ProfileDep, session: Session = SessionDep, catalog: Catalog = CatalogDep):
    mark_active(profile)
    out = make_queue(catalog, session, profile, body.size, set(body.exclude_ids), record=not body.for_later)
    session.commit()
    return out


@router.post("/{profile_id}/feedback", status_code=201)
def feedback(body: FeedbackIn, profile: Profile = ProfileDep, session: Session = SessionDep, catalog: Catalog = CatalogDep):
    if body.kind not in FEEDBACK_KINDS:
        raise HTTPException(400, f"kind must be one of {FEEDBACK_KINDS}")
    if body.track_id not in catalog.id_to_idx:
        raise HTTPException(404, "track not found")
    session.add(
        Feedback(
            profile_id=profile.id,
            track_id=body.track_id,
            kind=body.kind,
            progress=body.fraction(),
            source=body.source,
            recommendation_id=own_impression(session, profile, body.track_id, body.recommendation_id),
        )
    )
    mark_active(profile)
    session.commit()
    return {"ok": True, "kind": body.kind}


@router.post("/{profile_id}/plays", status_code=201)
def play(body: PlayIn, profile: Profile = ProfileDep, session: Session = SessionDep, catalog: Catalog = CatalogDep):
    if body.track_id not in catalog.id_to_idx:
        raise HTTPException(404, "track not found")
    row = Play(profile_id=profile.id, track_id=body.track_id, video_id=body.video_id, source=body.source)
    session.add(row)
    mark_active(profile)
    session.commit()
    # the id goes back so the end of the song can be reported against this play and no other: 878
    # (profile, track) pairs have been played more than once, and the pair alone cannot tell them apart
    return {"ok": True, "play_id": row.id}


@router.patch("/{profile_id}/plays/{play_id}")
def update_play(play_id: int, body: PlayUpdate, profile: Profile = ProfileDep, session: Session = SessionDep):
    """Record how much of a play was actually heard.

    The play is looked up inside this listener's own history, so one profile cannot write on
    another's. The listened time only ever grows: the client reports on the way out of a song and
    again if the tab is closed first, and those can arrive in either order — keeping the larger makes
    a repeated report harmless instead of letting a late, smaller one erase what was heard.
    """
    row = session.scalar(select(Play).where(Play.id == play_id, Play.profile_id == profile.id))
    if row is None:
        raise HTTPException(404, "play not found")
    row.listened_ms = max(row.listened_ms or 0, body.listened_ms)
    if body.duration_ms is not None:
        row.duration_ms = body.duration_ms
    if body.source is not None:
        row.source = body.source
    mark_active(profile)
    session.commit()
    return {"ok": True, "listened_ms": row.listened_ms}


@router.get("/{profile_id}/history", response_model=list[HistoryItem])
def history(
    limit: int = Query(default=50, ge=1, le=200),
    profile: Profile = ProfileDep,
    session: Session = SessionDep,
    catalog: Catalog = CatalogDep,
):
    plays = (
        session.execute(select(Play).where(Play.profile_id == profile.id).order_by(Play.id.desc()).limit(limit)).scalars().all()
    )
    verdict: dict[str, str] = {}
    for tid, kind in session.execute(
        select(Feedback.track_id, Feedback.kind)
        .where(Feedback.profile_id == profile.id, Feedback.kind.in_(("like", "dislike")))
        .order_by(Feedback.id)
    ):
        verdict[tid] = kind
    out: list[HistoryItem] = []
    for p in plays:
        t = catalog.get(p.track_id)
        if t:
            out.append(
                HistoryItem(track=TrackOut(**t.to_dict()), played_at=as_utc(p.started_at), feedback=verdict.get(p.track_id))
            )
    return out


def clear_steering(profile: Profile) -> None:
    """Forget the request that was steering the queue — all of it.

    Five fields steer a queue, and clearing one leaves the other four in charge: the button that
    says "clear" was leaving the card matches, the seeds and the reranker's picks — the largest
    single term in the score — still driving the queue the listener had just dismissed.
    """
    profile.active_filters = None
    profile.active_label = None
    profile.active_text = None
    profile.active_seeds = None
    profile.active_picks = None


@router.delete("/{profile_id}/taste", response_model=ProfileOut)
def reset_taste(profile: Profile = ProfileDep, session: Session = SessionDep):
    """Forget everything this listener has taught the DJ, and keep the listener.

    Likes, dislikes, skips, completions, what was played and what was recommended — all of it goes,
    so the next queue is a cold start again. What they chose at onboarding stays, because they chose
    it on purpose; leaving the profile entirely is the client's business, not a row in this table.
    """
    for table in (Feedback, Play, Recommendation):
        session.execute(delete(table).where(table.profile_id == profile.id))
    clear_steering(profile)
    profile.recent_requests = None
    # the set put aside was chosen from what is being forgotten
    profile.held, profile.held_at, profile.held_played_at = None, None, None
    session.commit()
    return profile_out(profile, session)


@router.delete("/{profile_id}/filters", response_model=ProfileOut)
def clear_filters(profile: Profile = ProfileDep, session: Session = SessionDep):
    clear_steering(profile)
    session.commit()
    return profile_out(profile, session)


__all__ = ["router", "make_queue", "profile_out", "describe_filters", "llm_budget_left", "charge_llm_use"]
