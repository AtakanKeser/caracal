"""SQLite persistence: listener profiles, feedback events, play history, video links."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from caracal.config import get_settings

FEEDBACK_KINDS = ("like", "dislike", "skip", "complete")


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return uuid.uuid4().hex


def as_utc(dt: datetime) -> datetime:
    """SQLite drops the timezone; every timestamp we store is UTC, so put it back."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    pass


class Profile(Base):
    """A listener. No password: the id acts as a bearer token stored by the client."""

    __tablename__ = "profiles"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80), default="Listener")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # browser locale such as "tr-TR"; picks the preview store front, never a language preference
    locale: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # sign in with google: the account's subject id (unique), verified e-mail and picture
    google_sub: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # commercial plan ("free" | "pro") and the free plan's daily LLM command budget
    plan: Mapped[str] = mapped_column(String(16), default="free")
    llm_day: Mapped[str | None] = mapped_column(String(10), nullable=True)  # YYYY-MM-DD of the counter below
    llm_used: Mapped[int] = mapped_column(Integer, default=0)
    # answers from the onboarding screen: {"families": [...], "decades": [...], "moods": [...], "seed_track_ids": [...]}
    onboarding: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # the filter set currently steering the queue (set by chat commands), plus a human label
    active_filters: Mapped[list | None] = mapped_column(JSON, nullable=True)
    active_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # what the card index made of the same request: {"query": str, "ids": [...], "scores": [...]}.
    # Kept with the request so a refill continues it without asking the text index again.
    active_text: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # tracks the request named or was told to start from, resolved to catalog ids
    active_seeds: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # the last few requests, newest last, so "bir önceki isteğime dön" has one to go back to
    recent_requests: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # When this listener was last here, and when the visit before that ended. Without the second
    # one nothing can tell a coffee break from three days away, and every "since you were last
    # here" line is really a recap of the listener's own last session read back to them.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    previous_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A set put aside for next time: {"track_ids": [...], "note": str, "context": {...}}. Kept on the
    # server rather than in the browser so that what was waiting is still waiting on another device,
    # and so that "this was chosen before you got here" is something the server can vouch for.
    held: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # activity, not arrival: the last time anything said the listener was here
    active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # the first activity after VISIT_GAP of quiet; only held `waiting` reads it; last_seen_at/previous_seen_at
    # keep their meaning for the since-stats
    visit_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # when the listener last started the held set; a played set is not waiting
    held_played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # ids the reranker put at the front of this request, best first
    active_picks: Mapped[list | None] = mapped_column(JSON, nullable=True)

    feedback: Mapped[list[Feedback]] = relationship(back_populates="profile", cascade="all, delete-orphan")
    plays: Mapped[list[Play]] = relationship(back_populates="profile", cascade="all, delete-orphan")


class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (Index("ix_feedback_profile_track", "profile_id", "track_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[str] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False)
    track_id: Mapped[str] = mapped_column(String(32), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # how far into the track the signal happened (0..1); mainly meaningful for skips
    progress: Mapped[float | None] = mapped_column(Float, nullable=True)
    # what was playing: preview (30 s clip) | youtube | apple; a preview completion is a weak signal
    source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Which impression this answers, when the client shows its hand. Without it an outcome has to be
    # guessed from (profile, track, day), and that guess is mostly arbitrary: of the 7,670 rows on
    # hand, only 939 (12.2%) match exactly one impression in the day before them, 4,978 (64.9%) match
    # two or more and 1,753 (22.9%) match none at all. Nullable because it is best-effort — clients
    # written before this column send nothing, and SET NULL keeps the signal when the impression it
    # pointed at is deleted (resetting a taste deletes impressions, and a like is worth more than
    # its provenance).
    recommendation_id: Mapped[int | None] = mapped_column(ForeignKey("recommendations.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    profile: Mapped[Profile] = relationship(back_populates="feedback")


class Play(Base):
    __tablename__ = "plays"
    __table_args__ = (Index("ix_plays_profile_time", "profile_id", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[str] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False)
    track_id: Mapped[str] = mapped_column(String(32), nullable=False)
    video_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # What was actually heard, reported when the song ends or the queue moves on; until now a play
    # row only ever said that something started. Wall-clock time with the pauses left out, so it is
    # not Feedback.progress (a fraction of one pass through a track) under another name.
    # SIGNAL_WEIGHTS cannot honestly be recalibrated without it: 7,414 of the 7,670 feedback rows on
    # hand (96.7%) came from the 30-second preview, where "complete" means half a minute, and that
    # playback mode is being retired — in the YouTube embed the same word means a whole song.
    listened_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # How long the thing playing actually was: the clip for a preview, the track for the rest.
    # Thirty seconds heard is a completed preview and an abandoned four-minute video, and nothing
    # else on the row tells those apart.
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # preview | youtube | apple, the same vocabulary as Feedback.source. video_id implies YouTube
    # but leaves preview and apple indistinguishable, and the weights are recalibrated per source.
    source: Mapped[str | None] = mapped_column(String(16), nullable=True)

    profile: Mapped[Profile] = relationship(back_populates="plays")


class TrackCard(Base):
    """The model-written half of a song's card: what it is about, when it fits, how it feels.

    Keyed by track and model, so two models' cards can sit side by side while one is being chosen.
    `confidence` is the model's own: "low" means it was guessing and the card is kept out of the
    index rather than pretending. Nothing here is a sourced fact; it is model inference, and the
    field names say so.
    """

    __tablename__ = "track_cards"

    track_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    model: Mapped[str] = mapped_column(String(40), primary_key=True)
    prompt_version: Mapped[int] = mapped_column(Integer, default=1)
    language: Mapped[str | None] = mapped_column(String(24), nullable=True)
    themes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    occasions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    moods: Mapped[list | None] = mapped_column(JSON, nullable=True)
    summary: Mapped[str | None] = mapped_column(String(300), nullable=True)
    confidence: Mapped[str] = mapped_column(String(8), default="low")  # high | medium | low
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GenreLabel(Base):
    """A genre family one source attached to a song, and exactly which source it was.

    Only guesses and where they came from live here: the catalog's own genres stay in the catalog and
    the stores' labels stay in track_facts. Keyed by track, family, source and version, so a second
    model or a later prompt sits beside the first instead of overwriting it, and a better source
    replaces a worse one by policy rather than by deleting evidence. Nothing in this table is shown to
    a listener; scripts/build_genre_tiers.py decides, under caracal/genre_policy.py, how far each row
    is trusted.

    An empty `family` records that the source was asked and had nothing usable to say, so a resumed
    run does not pay for the same silence twice, and a newer prompt that answered with nothing still
    replaces what an older one guessed.
    """

    __tablename__ = "genre_labels"
    __table_args__ = (Index("ix_genre_labels_source", "source", "version"),)

    track_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    family: Mapped[str] = mapped_column(String(24), primary_key=True)  # "" = asked, nothing usable
    source: Mapped[str] = mapped_column(String(16), primary_key=True)  # llm | audio-knn | artist
    version: Mapped[str] = mapped_column(String(64), primary_key=True)  # "gpt-5.4-mini/genre-v2", a pool snapshot, "own-v1"
    confidence: Mapped[str | None] = mapped_column(String(8), nullable=True)  # high | medium | low (llm only)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)  # vote share (audio-knn), evidence rows (artist)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TrackAudio(Base):
    """What listening to a song's thirty-second preview measured.

    Every row records the clip it came from and the versions of everything that read it, because a
    number without those is not reproducible: change the checkpoint or the clip length and the
    numbers move, and nothing here is worth keeping if it cannot be compared with what replaces it.
    Nothing of the audio itself is kept — only what was measured from it.
    """

    __tablename__ = "track_audio"

    track_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    pipeline: Mapped[str] = mapped_column(String(24), primary_key=True)  # what produced these numbers
    provider: Mapped[str | None] = mapped_column(String(16), nullable=True)  # where the clip came from
    clip_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # float16, CLAP audio space
    tempo: Mapped[float | None] = mapped_column(Float, nullable=True)
    key: Mapped[int | None] = mapped_column(Integer, nullable=True)  # pitch class 0-11, -1 unknown
    mode: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1 major, 0 minor, -1 unknown
    loudness: Mapped[float | None] = mapped_column(Float, nullable=True)  # LUFS over the clip
    rms: Mapped[float | None] = mapped_column(Float, nullable=True)
    centroid: Mapped[float | None] = mapped_column(Float, nullable=True)  # spectral centroid, Hz
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str | None] = mapped_column(String(120), nullable=True)  # why not, when not ok
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Recommendation(Base):
    """One slot of one queue as it was shown: what was recommended, where, from which path and why.

    Joined with Feedback and Play by (profile, track, time) to learn what became of each
    recommendation; that link is what an outcome metric or a learned ranker is built on. Being
    recommended is not being heard: a row here is an impression, nothing more.
    """

    __tablename__ = "recommendations"
    __table_args__ = (Index("ix_recs_profile_time", "profile_id", "created_at"), Index("ix_recs_track", "track_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[str] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False)
    queue_id: Mapped[str] = mapped_column(String(32), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    track_id: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)  # queue | command | play | held
    explore: Mapped[bool] = mapped_column(Boolean, default=False)
    # Which detour, if any: "discovery" (the scorer's best song outside the listener's families) or
    # "wildcard" (drawn at random, with the chance it had). Only wildcard rows answer the question the
    # rest of this table cannot: whether the scorer knows what this listener likes when it did not
    # choose what they heard. scripts/eval_wildcard.py reads them.
    explore_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    score_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)  # songs in the pool scored above it
    propensity: Mapped[float | None] = mapped_column(Float, nullable=True)  # a wildcard's chance of being drawn
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    dropped: Mapped[list | None] = mapped_column(JSON, nullable=True)
    catalog_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class VideoLink(Base):
    """Cached mapping from a catalog track to a YouTube video."""

    __tablename__ = "video_links"

    track_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    video_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # data_api. "ytdlp" and NULL are rows the removed scraper wrote: never served, see youtube.resolve
    source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    duration_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resolved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    unavailable: Mapped[bool] = mapped_column(Boolean, default=False)  # nothing found
    bad_video_ids: Mapped[list] = mapped_column(JSON, default=list)  # reported unplayable


class PreviewLink(Base):
    """Cached iTunes / Apple Music match for a track on one storefront (country)."""

    __tablename__ = "preview_links"

    track_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    country: Mapped[str] = mapped_column(String(2), primary_key=True, default="us")
    provider: Mapped[str | None] = mapped_column(String(16), nullable=True)  # itunes; "deezer" rows are quarantined
    apple_track_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # Apple Music catalog id (itunes only)
    preview_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    artwork_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    apple_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    link_url: Mapped[str | None] = mapped_column(String(500), nullable=True)  # the provider's page for the song
    title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    duration_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resolved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    unavailable: Mapped[bool] = mapped_column(Boolean, default=False)


class TrackFact(Base):
    """Metadata learned from a store lookup while resolving a preview.

    Most of the catalog came from datasets that left the year, genre and explicit flag blank; the
    stores know all three. Every preview the app resolves is a free lookup, so the gaps fill in on
    their own as people listen. scripts/build_catalog.py folds this table into the next rebuild.
    """

    __tablename__ = "track_facts"

    track_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    genre: Mapped[str | None] = mapped_column(String(80), nullable=True)  # the store's own label
    explicit: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="itunes")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class IntentCache(Base):
    """Parsed chat commands, keyed by a hash of the normalised message and the prompt version.

    The interpreter is a pure function of the message text, so one entry serves every listener.
    Only the hash is stored: the sentences people type never land on disk.
    """

    __tablename__ = "intent_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    intent: Mapped[dict] = mapped_column(JSON)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_hit_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- engine

_engine = None
_SessionLocal: sessionmaker[Session] | None = None


def get_engine():
    global _engine, _SessionLocal
    if _engine is None:
        settings = get_settings()
        url = settings.database_url
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        if url.startswith("sqlite:///"):
            settings.data_dir.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(url, connect_args=connect_args)
        if url.startswith("sqlite"):

            @event.listens_for(_engine, "connect")
            def _sqlite_pragmas(dbapi_conn, _record):
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.execute("PRAGMA journal_mode=WAL")
                cur.close()

        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
        Base.metadata.create_all(_engine)
        _migrate(_engine)
    return _engine


# columns added after the first release; create_all() does not alter existing tables
_ADDED_COLUMNS: list[tuple[str, str, str]] = [
    ("profiles", "locale", "VARCHAR(16)"),
    ("profiles", "plan", "VARCHAR(16) DEFAULT 'free'"),
    ("profiles", "google_sub", "VARCHAR(64)"),
    ("profiles", "email", "VARCHAR(200)"),
    ("profiles", "avatar_url", "VARCHAR(500)"),
    ("profiles", "llm_day", "VARCHAR(10)"),
    ("profiles", "llm_used", "INTEGER DEFAULT 0"),
    ("profiles", "active_text", "JSON"),
    ("profiles", "active_seeds", "JSON"),
    ("profiles", "recent_requests", "JSON"),
    ("profiles", "active_picks", "JSON"),
    ("profiles", "last_seen_at", "DATETIME"),
    ("profiles", "previous_seen_at", "DATETIME"),
    ("profiles", "held", "JSON"),
    ("profiles", "held_at", "DATETIME"),
    ("profiles", "active_at", "DATETIME"),
    ("profiles", "visit_started_at", "DATETIME"),
    ("profiles", "held_played_at", "DATETIME"),
    ("feedback", "progress", "FLOAT"),
    ("feedback", "source", "VARCHAR(16)"),
    # Tried against a copy of the live 560 MB database before being written here: SQLite accepts a
    # REFERENCES clause in ADD COLUMN as long as the default is NULL, the existing rows come back
    # with an empty link, and deleting an impression nulls its feedback instead of taking the row.
    ("feedback", "recommendation_id", "INTEGER REFERENCES recommendations(id) ON DELETE SET NULL"),
    ("plays", "listened_ms", "INTEGER"),
    ("recommendations", "explore_kind", "VARCHAR(16)"),
    ("recommendations", "score_rank", "INTEGER"),
    ("recommendations", "propensity", "FLOAT"),
    ("plays", "duration_ms", "INTEGER"),
    ("plays", "source", "VARCHAR(16)"),
    ("preview_links", "provider", "VARCHAR(16)"),
    ("preview_links", "link_url", "VARCHAR(500)"),
]


def _migrate(engine) -> None:
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, column, ddl in _ADDED_COLUMNS:
            if table in insp.get_table_names() and column not in {c["name"] for c in insp.get_columns(table)}:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))


def get_session() -> Iterator[Session]:
    """FastAPI dependency."""
    get_engine()
    assert _SessionLocal is not None
    with _SessionLocal() as session:
        yield session


def reset_engine_for_tests(url: str) -> None:
    """Point the module at a fresh database (used by the test-suite)."""
    global _engine, _SessionLocal
    get_settings().database_url = url
    _engine = None
    _SessionLocal = None
    get_engine()
