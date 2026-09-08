# data/

Not committed. Contents:

- `raw/cleaned_tracks.csv` — 256k Spotify tracks with audio features (Kaggle "Spotify 1921-2020" derivative)
- `raw/add_genres_state.json` — partial artist→genre crawl from the legacy project
- `catalog.parquet`, `features.npy`, `catalog_meta.json` — built by `uv run --directory backend python scripts/build_catalog.py`
- `caracal.sqlite3` — profiles, feedback, plays and the YouTube link cache (created on first run)
