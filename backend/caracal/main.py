"""FastAPI application. Run with:  uv run uvicorn caracal.main:app --reload --port 8010"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from caracal.audio import get_audio_space, refresh_audio_space
from caracal.cards import get_card_index
from caracal.catalog import get_catalog
from caracal.config import get_settings
from caracal.db import get_engine, get_session
from caracal.deps import get_interpreter
from caracal.music import apple_music_configured
from caracal.previews import get_preview_service
from caracal.routers import auth, catalog, command, music, profiles
from caracal.schemas import HealthOut
from caracal.youtube import get_video_service

log = logging.getLogger("caracal")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    cat = get_catalog()
    get_engine()
    interp = get_interpreter()
    videos = get_video_service()
    log.info(
        "catalog: %d tracks · genre tiers: %s · interpreter: %s · youtube: %s",
        cat.size,
        "on" if cat.tiers is not None else "off",
        interp.provider,
        videos.active,
    )
    threading.Thread(target=_warm_cards, args=(settings.data_dir, cat), daemon=True).start()
    stop_audio = threading.Event()
    threading.Thread(target=_warm_audio, args=(cat, stop_audio), daemon=True).start()
    yield
    stop_audio.set()


def _warm_cards(data_dir, catalog) -> None:
    """Load the card index and its model off the request path: the first query would otherwise wait
    the ~20 s it takes to load the sentence model, which the listener would feel as a hung chat."""
    index = get_card_index(data_dir, catalog)
    if index is not None:
        index.search("warm up", keep=1)
        log.info("card index ready: %d cards", len(index.rows))


AUDIO_REFRESH_S = 1800


def _warm_audio(catalog, stop: threading.Event) -> None:
    """Read the clip embeddings off the request path — whoever asks for the first queue would
    otherwise wait for every one of them to come out of the database — and pick up the songs the
    listening pass adds while the app is open, instead of standing still until the next restart."""
    get_audio_space(next(get_session()), catalog)
    while not stop.wait(AUDIO_REFRESH_S):
        try:
            refresh_audio_space(next(get_session()), catalog)
        except Exception:
            log.exception("could not refresh the audio space")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Caracal", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_origin_regex=settings.cors_origin_regex,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(catalog.router)
    app.include_router(profiles.router)
    app.include_router(command.router)
    app.include_router(music.router)
    app.include_router(auth.router)

    @app.get("/health", response_model=HealthOut, tags=["meta"])
    def health():
        return HealthOut(
            status="ok",
            catalog_size=get_catalog().size,
            interpreter=get_interpreter().provider,
            youtube=get_video_service().active,
            previews=get_preview_service().active,
            apple_music=apple_music_configured(),
            genre_tiers=get_catalog().tiers is not None,
        )

    return app


app = create_app()
