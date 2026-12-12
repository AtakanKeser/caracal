# Caracal

A conversational music DJ. Tell it what you feel like ("sad 90s hip hop", "play Bohemian Rhapsody",
"something energetic for the gym, nothing explicit"), it builds a queue from a 2.2-million-track catalog,
learns from what you like, skip and finish, and plays it.

![The Caracal app: the record playing now, and a request for late night jazz from the 60s with its reply](docs/images/studio.png)

**Sound sources are tiered.** The free tier plays 30-second previews from Apple's public
iTunes Search API (artwork, storefront-aware), streamed by the browser straight from Apple, and,
where a YouTube Data API key is configured, can switch to the official YouTube embed for full
videos. Listeners with an Apple Music subscription connect it and get full-length playback
through MusicKit. The free plan sends a daily budget of chat commands to the language model;
player controls and the rule-based interpreter are unlimited.

Two things this paragraph used to promise and no longer does: previews playing in the background
on phones, and MusicKit as the road to a mobile app and CarPlay. Apple licenses previews for
promotion, not as a listening product, YouTube's terms rule out background playback of the
embed, and an App Store app brings its own rules for both. See the launch review before building
towards either.

This is a ground-up rebuild of a 2025 prototype ("Fennec") that depended on Spotify's
recommendation, audio-feature and playback APIs. Those were closed to new apps, so the new
version needs no Spotify account and no Spotify playback, and keeps its own similarity model and
taste profile. The catalog the app reads by default is not yet its own: it is built from public
datasets of Spotify metadata. Its replacement, from MusicBrainz, ListenBrainz and Wikidata, is built
and measured ([below](#the-open-data-catalog)), but the app has not switched to it yet. The old code
is kept in [`legacy/`](legacy/) for reference.

## How it works

```
frontend (React + Vite)                     backend (FastAPI, Python 3.12)
┌───────────────────────────┐   HTTP/JSON  ┌──────────────────────────────────────┐
│ preview / YouTube /       │◄────────────►│ /profiles   taste profile, feedback   │
│ Apple Music player        │              │ /catalog    search, previews, videos  │
│ onboarding · queue · chat │              │ /command    natural language → intent │
└───────────────────────────┘              │ /music      MusicKit token, config    │
                                           └──────┬─────────────┬────────────┬────┘
                                                  │             │            │
                                     catalog.parquet     SQLite (profiles,   iTunes Search API,
                                     + features.npy      feedback, plays,    YouTube Data API,
                                     2.2M tracks,        media caches)       MusicKit
                                     numpy cosine kNN
```

- **Catalog** ([`backend/scripts/build_catalog.py`](backend/scripts/build_catalog.py)): three public sources merged
  into about 2.2 million tracks: the original 256k-track Kaggle set (release dates, popularity;
  its old pipeline had divided six features by 1000, fixed here), a 2.36M-track audio-feature set
  and a 114k-track set with genre labels, both fetched from the Hugging Face Hub without an
  account by `scripts/fetch_sources.py`. Duplicates and re-releases are folded, artist genres
  are propagated by artist name into 20 coarse families, and every track gets a language /
  region tag from its genres or the title's script and vocabulary. Nine standardized audio
  features form a unit vector per track; similarity is a single matrix product over the whole
  catalog (~50 ms). The datasets stop in 2021, because Spotify closed its audio-feature
  endpoints in November 2024 and nothing newer can be had with those nine features attached, so
  current music comes from Apple's per-country most-played feeds via
  [`scripts/fetch_new_releases.py`](backend/scripts/fetch_new_releases.py). Those rows carry a
  real release year, a store genre and a preview but no audio features: they are marked
  `has_features = false`, sit at the origin of the feature space so they score 0 against every
  taste profile rather than a misleading similarity, are reachable by name, genre and year, and take at most a quarter of any queue until features exist for them.
  The stores also answer the gaps the datasets left — 90% of the catalog has no year — so every
  preview the app resolves records what it learned in `track_facts`, which the next rebuild
  folds in. Text search runs on a SQLite FTS5 index with diacritic folding, so
  "gulumse" finds "Gülümse". Tracks with full metadata (year, popularity) get a small bonus in
  recommendation, so the long tail enriches similarity search without flooding cold starts.
- **Taste profile** ([`backend/caracal/recommender.py`](backend/caracal/recommender.py)): likes, completions,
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
- **Command interpreter** ([`backend/caracal/interpreter/`](backend/caracal/interpreter/)): player controls are
  matched instantly by rules. Everything else goes to Claude or an OpenAI model with a
  structured-output schema (`recommend | play | control | reset | chat`), with a rule-based
  parser as fallback and a circuit breaker so a dead API key never slows the app down.
- **Previews** ([`backend/caracal/previews/`](backend/caracal/previews/)): the iTunes Search API needs no key and
  returns, per storefront, a 30-second clip, artwork and the Apple Music catalog id that MusicKit
  later uses for full playback. It is the only source: it is rate limited (about 20 requests a
  minute) and there is no stand-in, because the one there was, Deezer's public search, allows no
  commercial use. Apple's clips are streamed by the browser straight from Apple and never pass
  through this server. Matches are scored like the YouTube ones and cached, a temporary rate limit
  is never cached, and `scripts/warm_previews.py` pre-resolves the most popular tracks at a safe
  pace. `scripts/audit_previews.py` on the 45-track sample found 42 on iTunes.
- **Apple Music** ([`backend/caracal/music.py`](backend/caracal/music.py)): with an Apple Developer account's Team ID
  and MusicKit key the backend signs ES256 developer tokens; the client then plays full songs
  with the listener's own subscription. Without the keys the feature is simply reported as off.
- **Playback** ([`backend/caracal/youtube/`](backend/caracal/youtube/)): each track is matched to a YouTube video
  by title similarity and duration, through the YouTube Data API. A key is required: there is
  no key-less search, because YouTube's terms rule scraping out. A pick must clear a minimum score (better no video than the wrong song), shorts,
  live streams and loops are excluded, and the final pick is verified with YouTube's oEmbed
  endpoint so the embed almost never hits an error. Matches are cached in SQLite; videos the
  embed still refuses are remembered and replaced. `scripts/audit_youtube.py` measures the
  match rate on a stratified sample; every search costs 100 quota units, so size it to the day.
  The player itself handles blocked autoplay, stalls, media keys and remembers the volume.
- **Knowledge cards** ([`backend/scripts/build_cards.py`](backend/scripts/build_cards.py),
  [`backend/caracal/cards.py`](backend/caracal/cards.py)): filters can match values, never meaning,
  so every track also has a card — its metadata written as a sentence, plus, where a model knew the
  song, what its lyrics are about, when it fits and how it feels
  ([`enrich_cards.py`](backend/scripts/enrich_cards.py), which keeps the model's own confidence and
  drops what it admitted was a guess). The cards are embedded with `multilingual-e5-base`, so a
  Turkish request reaches an English card with nothing translating in between, and the match rides
  with the request into the queue next to audio similarity. The index is optional: without it the
  app runs on filters and audio alone.

The full HTTP contract is in [`docs/api.md`](docs/api.md).

## The open-data catalog

The catalog that replaces the Spotify-derived one is built beside it, in `data/mb/`, from three open
(CC0) sources: MusicBrainz's exports, ListenBrainz's listening counts and Wikidata's genres.

| | in use | rebuilt |
|---|---:|---:|
| tracks | 2,192,339 | 3,555,222 |
| a known release year | 10.2 % | 98.4 % |
| a known language | 4.9 % | 92.6 % |
| ask suite, 128 chat scenarios | 88 % | 85–87 % |

- **The build** reads 32.1 million recordings, one sixteenth at a time to keep memory down: 19.5
  minutes, 4.1 GB at its peak ([`build_mb_catalog.py`](backend/scripts/build_mb_catalog.py)).
- **Listening counts** for all 32.1 million came from ListenBrainz's API in 32,150 requests, under
  its rate limit, in a run that resumes where it stopped
  ([`fetch_listens.py`](backend/scripts/fetch_listens.py)).
- **A source can be wrong.** One ListenBrainz endpoint mixed up its answers when asked for a list: a
  hundred artists came back as 9,857 rows with only 1,507 distinct pairs. What had been measured on
  those lists is marked void, and the fetchers now ask for one reference at a time.

The steps, and what the switch still needs, are in [`docs/rebuild.md`](docs/rebuild.md). Every
number, with how it was measured, is in [`docs/evals.md`](docs/evals.md).

## Running it

Requirements: [uv](https://docs.astral.sh/uv/), Node 20+, and the raw data in `data/raw/`
(see [`data/README.md`](data/README.md)).

```bash
# 1. backend
cd backend
uv sync                                     # installs Python 3.12 + dependencies
uv run python scripts/fetch_sources.py      # ~200 MB of public datasets → data/raw/
uv run python scripts/fetch_new_releases.py  # current chart songs → data/raw/new_releases.json
uv run python scripts/build_catalog.py      # ~110 s → data/catalog.parquet, features.npy, search.sqlite
uv run python scripts/enrich_cards.py --model gpt-5.4-nano --limit 260000 --batch  # ~$12, back within a day
uv run python scripts/enrich_cards.py --collect              # writes the cards the batch returned
uv run --group ml python scripts/build_cards.py --tier hot   # the semantic index (optional)
uv run uvicorn caracal.main:app --reload --port 8010

# 2. frontend (second terminal)
cd frontend
npm install
npm run dev                                 # http://localhost:5173 (any port in CORS_ORIGINS)
```

Copy [`.env.example`](.env.example) to `.env` in the repository root to add API keys. Nothing is
required to start: without keys the rule-based interpreter answers and previews play. YouTube
mode stays off until `YOUTUBE_API_KEY` is set.

| Variable | Effect |
|---|---|
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | enables the LLM interpreter (Anthropic wins if both are set) |
| `YOUTUBE_API_KEY` | turns YouTube mode on: video search through the official Data API (10k units/day ≈ 100 first-time matches, cached afterwards) |
| `APPLE_TEAM_ID`, `APPLE_MUSICKIT_KEY_ID`, `APPLE_MUSICKIT_PRIVATE_KEY_PATH` | enables Apple Music full playback (MusicKit) |
| `APPLE_AFFILIATE_TOKEN` | appended to Apple Music links |
| `GOOGLE_CLIENT_ID`, `SESSION_SECRET` | Sign in with Google and the session tokens it issues |
| `FREE_LLM_COMMANDS_PER_DAY` | daily language-model chat budget of the free plan |
| `RULES_FAST_PATH` | answer short, unambiguous commands from the rule parser instead of the model (default on) |
| `INTERPRETER` | force a provider: `rules`, `anthropic`, `openai` |
| `QUEUE_SIZE`, `MAX_PER_ARTIST_IN_QUEUE`, `RECENT_PLAY_WINDOW` | recommendation knobs |
| `WILDCARD_RATE` | share of a known listener's queues that carry one song drawn at random instead of chosen, so learning can be measured (`scripts/eval_wildcard.py`); default 0.5, 0 turns it off |

## Deploying

The frontend is a static Vite build (Vercel project `caracal`); the backend runs as a Docker
container with the prebuilt catalog (`backend/Dockerfile`, `backend/fly.toml`). Sign in with
Google needs an OAuth client id. Step by step: [`docs/deploy.md`](docs/deploy.md).

## Tests

```bash
cd backend
uv run pytest                 # 432 tests over a synthetic catalog, no network
uv run ruff check . && uv run ruff format --check .
uv run python scripts/smoke.py          # end-to-end against a running backend (real catalog + YouTube)
uv run python scripts/audit_youtube.py  # YouTube match quality on 45 sampled tracks (network)

# what the numbers in docs/evals.md come from
uv run python scripts/eval_chat.py            # 128 scenarios in 13 kinds of request, per-kind pass rate
uv run python scripts/eval_recommender.py     # does the queue learn from likes, dislikes and skips?
uv run --group ml python scripts/eval_cards.py  # can a request reach the right song through its card?
uv run python scripts/eval_spaces.py          # genre-family purity of an embedding space
uv run python scripts/metrics.py --days 14    # what became of the recommendations that were shown
```

## Layout

```
backend/caracal/        FastAPI app: catalog, recommender, interpreter, youtube, routers
backend/scripts/       build_catalog.py and build_mb_catalog.py (data pipelines), fetchers, evals, smoke.py
backend/tests/         pytest suite
frontend/src/          React app: hooks (player, profile, queue), components, api client
docs/api.md            HTTP contract
docs/rebuild.md        how the open-data catalog is built
docs/evals.md          what was measured, how, and what it showed
docs/reference/        screenshots of the 2025 prototype
legacy/                the original Spotify-based code (not runnable any more)
data/                  raw dataset, built catalog, SQLite database (not committed)
```
