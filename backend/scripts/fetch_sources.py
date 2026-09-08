"""Download the public datasets that extend the catalog beyond the original CSV.

Sources (Hugging Face Hub, no account needed):
  P-Arpan/Spotify_Audio_features_2.3M   2.36M tracks: name, artists, album, audio features
  maharshipandya/spotify-tracks-dataset 114k tracks with a genre label and popularity

Usage: uv run python scripts/fetch_sources.py
"""

from __future__ import annotations

from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
SOURCES = {
    "spotify_2m.parquet": "https://huggingface.co/datasets/P-Arpan/Spotify_Audio_features_2.3M/resolve/main/Spotify_Audio_features.parquet",
    "spotify_114k_genres.csv": "https://huggingface.co/datasets/maharshipandya/spotify-tracks-dataset/resolve/main/dataset.csv",
}


def main() -> int:
    RAW.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=True, timeout=None) as client:
        for filename, url in SOURCES.items():
            target = RAW / filename
            if target.exists() and target.stat().st_size > 1_000_000:
                print(f"{filename}: already present ({target.stat().st_size / 1e6:.0f} MB)")
                continue
            print(f"{filename}: downloading …")
            with client.stream("GET", url) as r, target.open("wb") as f:
                r.raise_for_status()
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
            print(f"{filename}: {target.stat().st_size / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
