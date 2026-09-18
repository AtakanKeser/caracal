"""Runtime configuration, read from environment variables and the repo-root .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(ROOT / ".env", ROOT / "backend" / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # storage
    data_dir: Path = ROOT / "data"
    database_url: str = f"sqlite:///{ROOT / 'data' / 'caracal.sqlite3'}"

    # http
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ]
    # Any Vercel deployment of the frontend (previews included), and any port on this machine.
    # The localhost half is what lets a second copy of the frontend — a design variant, a branch
    # checked out beside the first — talk to the same backend without editing a list of ports; a
    # page can only use it if it is already being served from this machine. Set this to your own
    # domain pattern in production, which replaces both halves.
    cors_origin_regex: str | None = r"https://.*\.vercel\.app|http://(localhost|127\.0\.0\.1):\d+"

    # language model used to interpret chat commands (first configured provider wins)
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-5"
    openai_api_key: str | None = None
    openai_model: str = "gpt-5-mini"
    interpreter: Literal["auto", "anthropic", "openai", "rules"] = "auto"

    # youtube
    youtube_api_key: str | None = None
    youtube_verify_embeds: bool = True  # confirm picks with the oEmbed endpoint before handing them out

    # apple music (MusicKit) – optional, enables full-length playback for subscribers
    apple_team_id: str | None = None
    apple_musickit_key_id: str | None = None
    apple_musickit_private_key: str | None = None  # PEM text, newlines may be written as \n
    apple_musickit_private_key_path: str | None = None
    apple_affiliate_token: str | None = None  # Apple Services performance partner "at" token

    # sign in with google (optional): the OAuth client id from Google Cloud Console; session tokens
    # are signed with SESSION_SECRET (generated and stored under data/ when unset)
    google_client_id: str | None = None
    session_secret: str | None = None

    # plans
    free_llm_commands_per_day: int = 40  # after this the free plan falls back to the rule interpreter
    # answer short, unambiguous commands ("sad 90s rock") from the rule parser instead of the model:
    # free and instant, at the cost of a plainer reply sentence
    rules_fast_path: bool = True
    # how much a card matching the listener's own words outweighs the general taste terms
    text_weight: float = 0.8

    # recommendation
    queue_size: int = 8
    max_per_artist_in_queue: int = 1
    recent_play_window: int = 200
    # Share of the queues that follow a known listener which carry one wildcard: a song drawn at random
    # from the plausible ones instead of chosen (recommender.WILDCARD_DEPTH). Costs one slot in eight
    # when it fires; it is the only way to measure whether the scorer has learned anybody. 0 turns it off.
    wildcard_rate: float = 0.5


@lru_cache
def get_settings() -> Settings:
    return Settings()
