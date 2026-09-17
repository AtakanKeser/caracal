# Deploying Caracal

Two pieces: the static frontend (Vercel) and the Python backend (a small always-on server,
because it keeps the 2.2-million-track catalog in memory and uses SQLite).

## Frontend on Vercel

The Vercel project **caracal** is deployed from the `frontend/` directory. In production the
client talks to the backend through the same origin: `frontend/vercel.json` rewrites
`/api/*` to the backend URL (`https://caracal-api.fly.dev` by default; change it if the backend
lives elsewhere). While the backend is not yet online the site shows a "backend offline" banner.

Two escape hatches without a redeploy:

- open the site with `?api=https://your-backend.example` once; the URL is remembered in the
  browser (`?api=reset` forgets it);
- or set `VITE_API_URL` in the Vercel project's environment variables and redeploy.

Deploy from a machine with the Vercel CLI (`npm i -g vercel`, `vercel login`):

```bash
cd frontend && vercel --prod
```

Make the site public: new Vercel projects protect *every* deployment (the production domain
included) with Vercel Authentication, which redirects visitors to a Vercel login. In the project's
**Settings → Deployment Protection** set Vercel Authentication to **Standard Protection** (previews
stay private, production becomes public) or turn it off. The production domain is
`https://caracal-de-cbb7.vercel.app` — `caracal.vercel.app` belongs to someone else, so the
account suffix stays until you attach your own domain.

The first production deployment was pushed through the Vercel connector, which set a custom
Build Command (`node build.mjs`, which unpacks a compressed copy of the sources and runs `vite build`) on the project. Before deploying from the
CLI, open **Settings → Build and Deployment** and switch the Build Command override off (the
default `npm run build` runs `tsc -b && vite build`).

## Backend on Fly.io (or any Docker host)

Requirements: the built catalog files in `data/` (`uv run --directory backend python scripts/fetch_sources.py`
then `scripts/build_catalog.py`), Docker, and the Fly CLI (`brew install flyctl`, `fly auth login`).

```bash
fly launch --no-deploy --copy-config --name caracal-api --region ams   # once, from the repo root; uses backend/fly.toml
fly volumes create caracal_data --size 1 --region ams                  # SQLite lives here
fly secrets set ANTHROPIC_API_KEY=... YOUTUBE_API_KEY=... GOOGLE_CLIENT_ID=... SESSION_SECRET=$(openssl rand -hex 32)
fly deploy --dockerfile backend/Dockerfile
fly logs
```

The image is about 330 MB of catalog plus dependencies; the machine needs ~2 GB of RAM
(`backend/fly.toml` asks for `shared-cpu-2x`, 2 GB, roughly $12–15 a month). `DATABASE_URL`
points at the mounted volume, `CORS_ORIGIN_REGEX` allows every `*.vercel.app` origin; add your
own domain to `CORS_ORIGINS` when you have one.

Any other Docker host works the same way:

```bash
docker build -f backend/Dockerfile -t caracal-backend .
docker run -d -p 8010:8010 -v caracal-data:/app/data/db --env-file .env caracal-backend
```

## Sign in with Google

1. Google Cloud Console → APIs & Services → Credentials → *Create credentials* → *OAuth client ID*,
   type **Web application**.
2. Authorised JavaScript origins: `https://caracal-de-cbb7.vercel.app` (and your domain, and
   `http://localhost:5174` for development). No redirect URIs are needed (the button uses the
   Identity Services popup).
3. Put the client id in the backend environment as `GOOGLE_CLIENT_ID` (the frontend reads it from
   `GET /auth/config`). Set `SESSION_SECRET` to a long random string so sessions survive restarts.

Signing in attaches the anonymous profile to the Google account; signing in on another device
merges that device's anonymous listening into the account.

## Checklist before going public

- run `scripts/purge_unlicensed.py` (dry by default) once the evidence inventory is written: the
  scraper's video matches, Deezer's preview links, the vectors measured from store previews and the
  Spotify genre crawl are quarantined in code but still on disk until it runs;
- buy the domain (caracal.fm / caracalmusic.com were free on 2026-09-08) and add it in Vercel;
- a YouTube Data API key (`YOUTUBE_API_KEY`; without one YouTube mode is off) and, before any
  real traffic, YouTube's compliance audit for a higher quota — the default 10,000 units a day
  is about a hundred first-time matches; and a language-model key
  (`ANTHROPIC_API_KEY`) so the DJ chat is smarter than the rule interpreter;
- privacy policy and terms (KVKK / GDPR): the app stores a profile id, optional Google account
  e-mail, likes, skips and plays;
- warm the preview cache: `uv run python scripts/warm_previews.py --country tr --top 5000`.
