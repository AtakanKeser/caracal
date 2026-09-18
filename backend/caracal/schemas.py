"""Request / response models for the HTTP API."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, field_validator


class TrackOut(BaseModel):
    id: str
    name: str
    artists: list[str]
    primary_artist: str
    year: int
    popularity: int
    duration_ms: int
    explicit: bool
    genres: list[str]
    families: list[str]
    # None where the datasets never carried a value. Songs released after the feature dumps — the
    # current charts — have none at all, and they are deliberately in the catalogue and in queues,
    # so this is the normal case rather than an error, and saying `float` here was a lie that every
    # client believed until one of them called .toFixed() on a null.
    features: dict[str, float | None]
    region: str | None = None
    key: int | None = None  # pitch class, 0 = C … 11 = B
    mode: int | None = None  # 1 major, 0 minor


class VideoOut(BaseModel):
    track_id: str
    video_id: str
    title: str | None = None
    source: str | None = None
    duration_s: int | None = None


class PreviewOut(BaseModel):
    track_id: str
    country: str
    provider: str | None = None  # itunes
    link_url: str | None = None  # the provider's page for the song
    apple_track_id: int | None = None
    preview_url: str
    artwork_url: str | None = None
    apple_url: str | None = None
    title: str | None = None
    duration_s: int | None = None


class MusicConfigOut(BaseModel):
    previews: str  # "itunes"
    youtube: bool
    apple_music: bool  # MusicKit developer token available → full playback for subscribers
    affiliate_token: str | None = None


class AppleTokenOut(BaseModel):
    token: str
    expires_at: int


class QueueItemOut(BaseModel):
    track: TrackOut
    reason: str
    explore: bool = False  # the queue's detour slot: see explore_kind for which
    # "discovery": the scorer's best song outside the listener's usual families. "wildcard": drawn at
    # random from songs close to their taste, so it may well be inside those families.
    explore_kind: str | None = None
    # The impression this slot was logged as. The client hands it back with whatever the listener
    # does, which is the only way an outcome is attached to the slot that earned it rather than to
    # the most recent impression of the same song. None when the queue was not logged (a set built
    # to be put aside is in front of nobody yet).
    recommendation_id: int | None = None


class QueueOut(BaseModel):
    items: list[QueueItemOut]
    queue_id: str | None = None  # the impression record this queue was logged under
    label: str
    filters: list[dict[str, Any]]
    relaxed: bool
    dropped: list[str] = []  # soft rules given up to fill the queue, or "recent" when replays were allowed
    pool_size: int
    cold_start: bool


class HeldSet(BaseModel):
    """Songs set aside in an earlier visit, and whether they were really waiting."""

    track_ids: list[str] = []
    note: str | None = None
    context: dict | None = None
    made_at: datetime | None = None
    played_at: datetime | None = None  # when the listener last started it; a played set is not waiting
    # True only when it was written before this visit began — the server, not the browser, decides
    waiting: bool = False


HELD_CONTEXT_BYTES = 4096


class HeldIn(BaseModel):
    track_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=list, max_length=50)
    note: str | None = Field(default=None, max_length=300)
    context: dict | None = None
    # made_at of the waiting set this client showed the listener; a waiting set is only replaced by naming it
    replaces: datetime | None = None

    @field_validator("context")
    @classmethod
    def _context_is_small(cls, value: dict | None) -> dict | None:
        if value is not None and len(json.dumps(value, ensure_ascii=False).encode()) > HELD_CONTEXT_BYTES:
            raise ValueError(f"context is limited to {HELD_CONTEXT_BYTES} bytes")
        return value


class HeldPlayIn(BaseModel):
    made_at: datetime  # the made_at of the set the listener was shown


class ProfileStats(BaseModel):
    likes: int = 0
    dislikes: int = 0
    plays: int = 0
    # the gap the listener just came back across, and what happened before it
    last_seen_at: datetime | None = None
    previous_seen_at: datetime | None = None
    # the last sign the listener was here; every answer that marks the visit stamps it, so it is the server's "now"
    # to count "yesterday" from, where last_seen_at only moves on a profile read
    active_at: datetime | None = None
    away_seconds: float | None = None  # how long they were gone, None on a first visit
    plays_since: int = 0  # played in the session before this one, not in this one
    likes_since: int = 0
    new_artists_since: int = 0


class PlanOut(BaseModel):
    name: str  # free | pro
    llm_limit_per_day: int | None = None  # None = unlimited
    llm_remaining_today: int | None = None


class ProfileOut(BaseModel):
    id: str
    name: str
    created_at: datetime
    locale: str | None = None
    onboarding: dict[str, Any] | None
    active_filters: list[dict[str, Any]] | None
    active_label: str | None
    held: HeldSet | None = None
    stats: ProfileStats
    plan: PlanOut
    signed_in: bool = False
    email: str | None = None
    avatar_url: str | None = None


class AuthConfigOut(BaseModel):
    google_client_id: str | None = None


class GoogleSignInIn(BaseModel):
    credential: str = Field(min_length=20, max_length=4096)  # the ID token from Google Identity Services
    profile_id: str | None = Field(default=None, max_length=32)  # the anonymous profile in use, to attach or merge


class SessionOut(BaseModel):
    token: str
    profile: ProfileOut


class ProfileCreate(BaseModel):
    name: str = Field(default="Listener", max_length=80)
    locale: str | None = Field(default=None, max_length=16)  # e.g. "tr-TR" from navigator.language


class ProfileUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    locale: str | None = Field(default=None, max_length=16)


class OnboardingIn(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    locale: str | None = Field(default=None, max_length=16)
    families: list[str] = Field(default_factory=list, max_length=20)
    decades: list[int] = Field(default_factory=list, max_length=12)
    moods: list[str] = Field(default_factory=list, max_length=10)
    seed_track_ids: list[str] = Field(default_factory=list, max_length=20)


class QueueRequest(BaseModel):
    size: int = Field(default=8, ge=1, le=20)
    exclude_ids: list[str] = Field(default_factory=list, max_length=200)
    for_later: bool = False  # built to be put aside, not shown now: not logged as impressions


class FeedbackIn(BaseModel):
    track_id: str
    kind: str  # like | dislike | skip | complete
    # Which impression this answers, from the queue item the listener acted on. Optional, so a
    # client written before the field keeps working exactly as it did.
    recommendation_id: int | None = Field(default=None, ge=1)
    source: str | None = Field(default=None, max_length=16)  # preview | youtube | apple
    # where in the track it happened; either a 0..1 fraction or position + duration in seconds
    progress: float | None = Field(default=None, ge=0.0, le=1.0)
    position_s: float | None = Field(default=None, ge=0.0)
    duration_s: float | None = Field(default=None, gt=0.0)

    def fraction(self) -> float | None:
        if self.progress is not None:
            return self.progress
        if self.position_s is not None and self.duration_s:
            return max(0.0, min(1.0, self.position_s / self.duration_s))
        return None


class PlayIn(BaseModel):
    track_id: str
    video_id: str | None = None
    # Which player carried the sound. Reported at the start, where it is already known, so a play
    # whose end is never reported (the tab is closed, the browser is killed) still says what it was.
    source: str | None = Field(default=None, max_length=16)  # preview | youtube | apple


# Nothing is heard for longer than the sitting it happened in. Six hours is far past the longest
# track anyone will queue and still rejects the nonsense a broken clock produces; a client that
# confuses its units lands in a 422 instead of quietly poisoning the accounting.
MAX_LISTENED_MS = 6 * 60 * 60 * 1000


class PlayUpdate(BaseModel):
    """What became of a play, sent when the song ends or the queue moves on.

    `listened_ms` is wall-clock time with the pauses left out, not a position in the track: a
    listener who pauses for an hour in the middle has still only heard what they heard.
    """

    listened_ms: int = Field(ge=0, le=MAX_LISTENED_MS)
    # the length of what was playing — the clip for a preview, the whole track otherwise
    duration_ms: int | None = Field(default=None, ge=0, le=MAX_LISTENED_MS)
    source: str | None = Field(default=None, max_length=16)


class UnplayableIn(BaseModel):
    video_id: str


class CommandIn(BaseModel):
    message: str = Field(min_length=1, max_length=500)


class IntentOut(BaseModel):
    kind: str
    action: str | None = None
    reply: str
    filters: list[dict[str, Any]]
    query: str | None = None
    provider: str
    llm_remaining_today: int | None = None  # None = unlimited (pro plan or no LLM configured)


class CommandOut(BaseModel):
    intent: IntentOut
    queue: QueueOut | None = None


class FamilyOut(BaseModel):
    name: str
    count: int


class HistoryItem(BaseModel):
    track: TrackOut
    played_at: datetime
    feedback: str | None = None


class HealthOut(BaseModel):
    status: str
    catalog_size: int
    interpreter: str
    youtube: str
    previews: str = "itunes"
    apple_music: bool = False
    genre_tiers: bool = False  # a tier file matching this catalog and policy was loaded
