# Fennec AI DJ

A conversational music DJ. Tell it what you feel like ("sad 90s hip hop", "play Bohemian Rhapsody",
"something energetic for the gym, nothing explicit"), it builds a queue from a 222k-track catalog,
learns from what you like, skip and finish, and plays everything through the YouTube player.

This is a ground-up rebuild of a 2025 prototype that depended on Spotify's recommendation,
audio-feature and playback APIs. Those were closed to new apps, so the new version owns its
own catalog, similarity model and taste profile, and uses YouTube only as the sound source.
The old code is kept in [`legacy/`](legacy/) for reference.

## How it works

```
frontend (React + Vite)                     backend (FastAPI, Python 3.12)
┌───────────────────────────┐   HTTP/JSON  ┌──────────────────────────────────────┐
│ YouTube IFrame player     │◄────────────►│ /profiles   taste profile, feedback   │
│ onboarding · queue · chat │              │ /catalog    search, tracks, videos    │
└───────────────────────────┘              │ /command    natural language → intent │
                                           └──────┬─────────────┬────────────┬────┘
                                                  │             │            │
                                     catalog.parquet     SQLite (profiles,   YouTube
                                     + features.npy      feedback, plays,    Data API v3
                                     222k tracks,        video cache)        or yt-dlp
                                     numpy cosine kNN
```

- **Catalog** ([`backend/scripts/build_catalog.py`](backend/scripts/build_catalog.py)): the Kaggle
  "Spotify 1921–2020" audio-feature dataset, cleaned (the old pipeline had divided six features
  by 1000), de-duplicated, and enriched with artist genres folded into 20 coarse families.
  Nine standardized audio features form a unit vector per track; similarity is a single
  matrix product over the whole catalog (~20 ms).
- **Taste profile** ([`backend/fennec/recommender.py`](backend/fennec/recommender.py)): likes, completions,
  skips (weighed by how far the listener got) and dislikes become positive and negative
  vectors, weighted by recency; explicit verdicts always outrank implicit ones. Onboarding
  (genre families, decades, moods, a few loved songs) and the browser locale seed the cold
  start. Every track carries a language / region tag (from artist genres, or the title's
  script and vocabulary), so a Turkish listener gets Turkish and global music rather than
  random Filipino rock, and a cold queue mixes in the global mainstream until the listener
  confirms a region. Candidates are scored additively (similarity, dislike repulsion, family
  affinity, region, per-artist affinity, artist fatigue, era, popularity, a little noise); a
  queue is picked with one track per artist, near-duplicate suppression and, once the
  listener is known, one discovery slot outside their core genres. Chat filters narrow the
  pool and are relaxed step by step when they leave too few songs.
- **Command interpreter** ([`backend/fennec/interpreter/`](backend/fennec/interpreter/)): player controls are
  matched instantly by rules. Everything else goes to Claude or an OpenAI model with a
  structured-output schema (`recommend | play | control | reset | chat`), with a rule-based
  parser as fallback and a circuit breaker so a dead API key never slows the app down.
- **Playback** ([`backend/fennec/youtube/`](backend/fennec/youtube/)): each track is matched to a YouTube video
  by title similarity and duration, via the Data API when a key is configured and yt-dlp
  otherwise. A pick must clear a minimum score (better no video than the wrong song), shorts,
  live streams and loops are excluded, and the final pick is verified with YouTube's oEmbed
  endpoint so the embed almost never hits an error. Matches are cached in SQLite; videos the
  embed still refuses are remembered and replaced. `scripts/audit_youtube.py` measures the
  match rate on a stratified sample (last run: 43/45 matched, 100 % of them embeddable).
  The player itself handles blocked autoplay, stalls, media keys and remembers the volume.

The full HTTP contract is in [`docs/api.md`](docs/api.md).

## Running it

Requirements: [uv](https://docs.astral.sh/uv/), Node 20+, and the raw data in `data/raw/`
(see [`data/README.md`](data/README.md)).

```bash
# 1. backend
cd backend
uv sync                                     # installs Python 3.12 + dependencies
uv run python scripts/build_catalog.py      # ~10 s → data/catalog.parquet, features.npy
uv run uvicorn fennec.main:app --reload --port 8010

# 2. frontend (second terminal)
cd frontend
npm install
npm run dev                                 # http://localhost:5173 (any port in CORS_ORIGINS)
```

Copy [`.env.example`](.env.example) to `.env` in the repository root to add API keys. Nothing is
required: without keys the rule-based interpreter and yt-dlp search are used.

| Variable | Effect |
|---|---|
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | enables the LLM interpreter (Anthropic wins if both are set) |
| `YOUTUBE_API_KEY` | uses the official Data API (10k units/day ≈ 100 new tracks) before yt-dlp |
| `INTERPRETER`, `YOUTUBE_RESOLVER` | force a provider: `rules`, `anthropic`, `openai` / `data_api`, `ytdlp` |
| `QUEUE_SIZE`, `MAX_PER_ARTIST_IN_QUEUE`, `RECENT_PLAY_WINDOW` | recommendation knobs |

## Tests

```bash
cd backend
uv run pytest                 # 52 tests over a synthetic catalog, no network
uv run ruff check . && uv run ruff format --check .
uv run python scripts/smoke.py          # end-to-end against a running backend (real catalog + YouTube)
uv run python scripts/audit_youtube.py  # YouTube match quality on 45 sampled tracks (network)
```

## Layout

```
backend/fennec/        FastAPI app: catalog, recommender, interpreter, youtube, routers
backend/scripts/       build_catalog.py (data pipeline), smoke.py
backend/tests/         pytest suite
frontend/src/          React app: hooks (player, profile, queue), components, api client
docs/api.md            HTTP contract
docs/reference/        screenshots of the 2025 prototype
legacy/                the original Spotify-based code (not runnable any more)
data/                  raw dataset, built catalog, SQLite database (not committed)
```
