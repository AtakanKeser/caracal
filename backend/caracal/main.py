"""FastAPI application. Run with:  uv run uvicorn caracal.main:app --reload --port 8010"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from caracal.catalog import get_catalog
from caracal.config import get_settings
from caracal.db import get_engine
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
    cat = get_catalog()
    get_engine()
    interp = get_interpreter()
    videos = get_video_service()
    log.info("catalog: %d tracks · interpreter: %s · youtube: %s", cat.size, interp.provider, videos.active)
    yield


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
        )

    return app


app = create_app()
