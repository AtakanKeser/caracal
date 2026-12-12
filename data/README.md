# data/

Not committed. Contents:

- `raw/cleaned_tracks.csv` — 256k Spotify tracks with audio features, release dates and popularity (the original project's data)
- `raw/add_genres_state.json` — artist genres left from the legacy project; optional, and on its way out
- `raw/spotify_2m.parquet`, `raw/spotify_114k_genres.csv` — public Hugging Face datasets fetched by `uv run --directory backend python scripts/fetch_sources.py`
- `catalog.parquet`, `features.npy`, `search.sqlite`, `catalog_meta.json` — built by `uv run --directory backend python scripts/build_catalog.py` (about 2.2M tracks, ~100 s)
- `caracal.sqlite3` — profiles, feedback, plays and the media caches (created on first run)
