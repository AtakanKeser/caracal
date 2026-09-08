"""Test fixtures: a tiny synthetic catalog, a temporary SQLite database, fake YouTube search."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from caracal import catalog as catalog_mod  # noqa: E402
from caracal import db as db_mod  # noqa: E402
from caracal import deps  # noqa: E402
from caracal import previews as pv  # noqa: E402
from caracal import youtube as yt  # noqa: E402
from caracal.config import get_settings  # noqa: E402
from caracal.interpreter import Interpreter  # noqa: E402

FEATURES = [
    "danceability",
    "energy",
    "valence",
    "acousticness",
    "instrumentalness",
    "speechiness",
    "liveness",
    "loudness",
    "tempo",
]
FAMILIES = ["pop", "rock", "hip hop", "jazz", "turkish", "electronic"]


def _rows() -> list[dict]:
    rng = np.random.default_rng(7)
    rows = []
    regions = {"turkish": "turkish", "electronic": "", "jazz": "", "pop": "", "rock": "", "hip hop": ""}
    spec = [  # (artist, family, year, energy, valence)
        ("Queen", "rock", 1975, 0.8, 0.6),
        ("Queen", "rock", 1980, 0.85, 0.7),
        ("Nirvana", "rock", 1991, 0.9, 0.3),
        ("Radiohead", "rock", 1997, 0.5, 0.2),
        ("Madonna", "pop", 1984, 0.75, 0.8),
        ("ABBA", "pop", 1976, 0.7, 0.9),
        ("Dua Lipa", "pop", 2020, 0.8, 0.75),
        ("Adele", "pop", 2011, 0.4, 0.25),
        ("Nas", "hip hop", 1994, 0.7, 0.4),
        ("Kendrick Lamar", "hip hop", 2015, 0.75, 0.35),
        ("Miles Davis", "jazz", 1959, 0.3, 0.5),
        ("John Coltrane", "jazz", 1965, 0.35, 0.45),
        ("Sezen Aksu", "turkish", 1990, 0.5, 0.4),
        ("Tarkan", "turkish", 1998, 0.85, 0.85),
        ("Daft Punk", "electronic", 2001, 0.9, 0.7),
        ("Aphex Twin", "electronic", 1999, 0.6, 0.3),
    ]
    for n, (artist, fam, year, energy, valence) in enumerate(spec):
        for k in range(3):
            rows.append(
                {
                    "id": f"t{n:02d}{k}",
                    "name": f"{artist} song {k}" if k else f"{artist.split()[0]} anthem",
                    "artists": [artist],
                    "artist_ids": [f"a{n}"],
                    "primary_artist": artist,
                    "year": year + k,
                    "popularity": int(rng.integers(20, 95)),
                    "duration_ms": int(rng.integers(150_000, 300_000)),
                    "explicit": bool(fam == "hip hop"),
                    "genres": [fam, f"{fam} sub"],
                    "families": [fam],
                    "region": "korean" if artist == "Aphex Twin" else regions[fam],
                    "danceability": float(np.clip(0.5 + rng.normal(0, 0.15), 0, 1)),
                    "energy": float(np.clip(energy + rng.normal(0, 0.05), 0, 1)),
                    "valence": float(np.clip(valence + rng.normal(0, 0.05), 0, 1)),
                    "acousticness": float(np.clip((0.8 if fam == "jazz" else 0.2) + rng.normal(0, 0.1), 0, 1)),
                    "instrumentalness": float(
                        np.clip((0.7 if fam in ("jazz", "electronic") else 0.05) + rng.normal(0, 0.1), 0, 1)
                    ),
                    "speechiness": float(np.clip((0.3 if fam == "hip hop" else 0.05) + rng.normal(0, 0.02), 0, 1)),
                    "liveness": float(np.clip(0.15 + rng.normal(0, 0.05), 0, 1)),
                    "loudness": float(-6 - (1 - energy) * 10 + rng.normal(0, 1)),
                    "tempo": float(90 + energy * 60 + rng.normal(0, 5)),
                    "key": 0,
                    "mode": 1,
                }
            )
    return rows


@pytest.fixture(scope="session")
def catalog_dir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("catalog")
    df = pd.DataFrame(_rows())
    df.to_parquet(d / "catalog.parquet", index=False)
    feats = df[FEATURES].to_numpy(dtype="float64")
    means, stds = feats.mean(axis=0), feats.std(axis=0)
    stds[stds == 0] = 1
    z = (feats - means) / stds
    z = z / np.linalg.norm(z, axis=1, keepdims=True)
    np.save(d / "features.npy", z.astype("float32"))
    (d / "catalog_meta.json").write_text(
        json.dumps(
            {
                "similarity_features": FEATURES,
                "feature_means": means.tolist(),
                "feature_stds": stds.tolist(),
                "families": FAMILIES,
                "stats": {},
            }
        )
    )
    return d


@pytest.fixture(scope="session")
def catalog(catalog_dir) -> catalog_mod.Catalog:
    cat = catalog_mod.Catalog(catalog_dir)
    catalog_mod.set_catalog(cat)
    return cat


class FakeResolver:
    name = "fake"

    def __init__(self):
        self.calls: list[str] = []

    def search(self, query: str, limit: int = 5):
        self.calls.append(query)
        artist = query.split(" - ")[0]
        return [
            yt.VideoCandidate(
                video_id=f"vid_{len(self.calls)}_karaoke", title=f"{query} karaoke", duration_s=200, channel="KaraokeKing"
            ),
            yt.VideoCandidate(
                video_id=f"vid_{len(self.calls)}_ok",
                title=f"{query} (Official Audio)",
                duration_s=210,
                channel=f"{artist} - Topic",
            ),
            yt.VideoCandidate(
                video_id=f"vid_{len(self.calls)}_loop", title=f"{query} 1 hour loop", duration_s=3600, channel="Loops"
            ),
        ]


@pytest.fixture()
def fake_resolver() -> FakeResolver:
    return FakeResolver()


class FakePreviewResolver:
    name = "fake-itunes"

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def search(self, track, country: str, limit: int = 6):
        self.calls.append((f"{track.primary_artist} - {track.name}", country))
        dur = int(track.duration_ms / 1000)
        return [
            pv.PreviewCandidate(
                "itunes",
                1001,
                track.name,
                track.primary_artist,
                dur,
                "https://audio/preview.m4a",
                "https://img/600x600bb.jpg",
                "https://music.apple.com/x",
            ),
            pv.PreviewCandidate(
                "itunes", 1002, f"{track.name} (Karaoke)", "Karaoke Kings", dur, "https://audio/k.m4a", None, None
            ),
        ]


@pytest.fixture()
def fake_previews() -> FakePreviewResolver:
    return FakePreviewResolver()


@pytest.fixture()
def app_client(catalog, tmp_path, fake_resolver, fake_previews, monkeypatch):
    from fastapi.testclient import TestClient

    settings = get_settings()
    monkeypatch.setattr(settings, "interpreter", "rules")
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "queue_size", 4)  # the fixture catalog is tiny
    monkeypatch.setattr(settings, "youtube_verify_embeds", False)  # no network in tests
    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'test.sqlite3'}")
    deps.set_interpreter(Interpreter(settings, families=catalog.families))
    yt.set_video_service(yt.VideoService(settings, resolvers=[fake_resolver], checker=None))
    pv.set_preview_service(pv.PreviewService(resolvers=[fake_previews]))
    for key in ("apple_team_id", "apple_musickit_key_id", "apple_musickit_private_key", "apple_musickit_private_key_path"):
        monkeypatch.setattr(settings, key, None)

    from caracal.main import app

    with TestClient(app) as client:
        yield client

    yt.set_video_service(None)
    pv.set_preview_service(None)
    deps.set_interpreter(None)
