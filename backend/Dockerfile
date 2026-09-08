# Caracal backend: FastAPI + the prebuilt 2.2M-track catalog.
#
# Build the catalog on your machine first (see README), then from the repository root:
#   docker build -f backend/Dockerfile -t caracal-backend .
#   docker run -p 8010:8010 -v caracal-data:/app/data/db --env-file .env caracal-backend
#
# The image carries data/catalog.parquet, features.npy, search.sqlite and catalog_meta.json
# (about 330 MB). The SQLite database with profiles lives in /app/data/db (mount a volume).

FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/caracal ./caracal
COPY backend/scripts ./scripts
RUN uv sync --frozen --no-dev

# prebuilt catalog artifacts (not the raw sources)
WORKDIR /app
COPY data/catalog.parquet data/features.npy data/search.sqlite data/catalog_meta.json ./data/
RUN mkdir -p /app/data/db

ENV DATABASE_URL=sqlite:////app/data/db/caracal.sqlite3 \
    DATA_DIR=/app/data \
    YOUTUBE_RESOLVER=auto \
    PORT=8010
EXPOSE 8010
WORKDIR /app/backend
CMD ["sh", "-c", "uv run --no-sync uvicorn caracal.main:app --host 0.0.0.0 --port ${PORT}"]
