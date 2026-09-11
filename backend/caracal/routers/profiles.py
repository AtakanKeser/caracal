"""Listener profiles: onboarding, feedback, play history and queue generation."""

from __future__ import annotations

import secrets
from datetime import timedelta

import numpy as np
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from caracal.catalog import Catalog
from caracal.config import get_settings
from caracal.db import FEEDBACK_KINDS, Feedback, Play, Profile, Recommendation, as_utc, utcnow
from caracal.deps import CatalogDep, ProfileDep, SessionDep
from caracal.recommender import build_profile, build_queue, describe_filters
from caracal.schemas import (
    FeedbackIn,
    HeldIn,
    HeldSet,
    HistoryItem,
    OnboardingIn,
    PlanOut,
    PlayIn,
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


def held_out(profile: Profile) -> HeldSet | None:
    """The set put aside, and whether it was genuinely waiting.

    Waiting means written before this visit began, which only the server can vouch for: a browser
    can always claim a set it made a minute ago was there all along.
    """
    if not profile.held or not profile.held_at:
        return None
    made = as_utc(profile.held_at)
    edge = as_utc(profile.previous_seen_at) if profile.previous_seen_at else None
    return HeldSet(
        track_ids=list(profile.held.get("track_ids") or [])[:50],
        note=profile.held.get("note"),
        context=profile.held.get("context"),
        made_at=made,
        waiting=edge is not None and made <= edge,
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


def record_queue(
    session: Session,
    profile_id: str,
    entries: list[tuple[str, float | None, str, bool]],
    *,
    source: str,
    label: str | None,
    dropped: list[str] | None,
    catalog_size: int,
) -> str:
    """Log every slot of a queue as an impression (track id, score, reason, explore) and return the
    queue id. What became of each impression is read back from feedback and plays later."""
    queue_id = secrets.token_hex(8)
    session.add_all(
        Recommendation(
            profile_id=profile_id,
            queue_id=queue_id,
            position=i,
            track_id=track_id,
            source=source,
            explore=explore,
            score=score,
            reason=(reason or "")[:120] or None,
            label=(label or "")[:200] or None,
            dropped=dropped or None,
            catalog_size=catalog_size,
        )
        for i, (track_id, score, reason, explore) in enumerate(entries)
    )
    session.commit()
    return queue_id


def make_queue(
    catalog: Catalog, session: Session, profile: Profile, size: int, exclude: set[str] | None = None, source: str = "queue"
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
    )
    label = profile.active_label or seed_label(catalog, profile) or ("Your taste" if not tp.is_cold else "Getting to know you")
    queue_id = record_queue(
        session,
        profile.id,
        [(r.track.id, r.score, r.reason, r.explore) for r in result.items],
        source=source,
        label=label,
        dropped=result.dropped,
        catalog_size=catalog.size,
    )
    return QueueOut(
        items=[QueueItemOut(track=TrackOut(**r.track.to_dict()), reason=r.reason, explore=r.explore) for r in result.items],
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
    out = profile_out(profile, session)
    session.commit()
    return out


@router.put("/{profile_id}/held", response_model=ProfileOut)
def put_held(body: HeldIn, profile: Profile = ProfileDep, session: Session = SessionDep):
    """Put a set aside for next time. The stamp is the server's, so it cannot be backdated."""
    profile.held = {"track_ids": body.track_ids, "note": body.note, "context": body.context}
    profile.held_at = utcnow()
    session.commit()
    return profile_out(profile, session)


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
    return make_queue(catalog, session, profile, body.size, set(body.exclude_ids))


@router.post("/{profile_id}/feedback", status_code=201)
def feedback(body: FeedbackIn, profile: Profile = ProfileDep, session: Session = SessionDep, catalog: Catalog = CatalogDep):
    if body.kind not in FEEDBACK_KINDS:
        raise HTTPException(400, f"kind must be one of {FEEDBACK_KINDS}")
    if body.track_id not in catalog.id_to_idx:
        raise HTTPException(404, "track not found")
    session.add(
        Feedback(profile_id=profile.id, track_id=body.track_id, kind=body.kind, progress=body.fraction(), source=body.source)
    )
    session.commit()
    return {"ok": True, "kind": body.kind}


@router.post("/{profile_id}/plays", status_code=201)
def play(body: PlayIn, profile: Profile = ProfileDep, session: Session = SessionDep, catalog: Catalog = CatalogDep):
    if body.track_id not in catalog.id_to_idx:
        raise HTTPException(404, "track not found")
    session.add(Play(profile_id=profile.id, track_id=body.track_id, video_id=body.video_id))
    session.commit()
    return {"ok": True}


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
    session.commit()
    return profile_out(profile, session)


@router.delete("/{profile_id}/filters", response_model=ProfileOut)
def clear_filters(profile: Profile = ProfileDep, session: Session = SessionDep):
    clear_steering(profile)
    session.commit()
    return profile_out(profile, session)


__all__ = ["router", "make_queue", "profile_out", "describe_filters", "llm_budget_left", "charge_llm_use"]
