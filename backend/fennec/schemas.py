"""Request / response models for the HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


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
    features: dict[str, float]
    region: str | None = None


class VideoOut(BaseModel):
    track_id: str
    video_id: str
    title: str | None = None
    source: str | None = None
    duration_s: int | None = None


class QueueItemOut(BaseModel):
    track: TrackOut
    reason: str
    explore: bool = False  # the queue's discovery slot, outside the listener's usual families


class QueueOut(BaseModel):
    items: list[QueueItemOut]
    label: str
    filters: list[dict[str, Any]]
    relaxed: bool
    pool_size: int
    cold_start: bool


class ProfileStats(BaseModel):
    likes: int = 0
    dislikes: int = 0
    plays: int = 0


class ProfileOut(BaseModel):
    id: str
    name: str
    created_at: datetime
    locale: str | None = None
    onboarding: dict[str, Any] | None
    active_filters: list[dict[str, Any]] | None
    active_label: str | None
    stats: ProfileStats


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


class FeedbackIn(BaseModel):
    track_id: str
    kind: str  # like | dislike | skip | complete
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
