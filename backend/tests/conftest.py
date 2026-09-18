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

from build_catalog import FAMILY_PATTERNS  # noqa: E402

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


def write_catalog(d: Path, rows: list[dict], families: list[str] = FAMILIES) -> Path:
    """Write a catalog directory holding exactly `rows`: the parquet, the feature matrix and the meta.

    Rows marked has_features=False sit at the origin of the feature matrix, as the build puts them.
    """
    d.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_parquet(d / "catalog.parquet", index=False)
    feats = df[FEATURES].to_numpy(dtype="float64")
    has = df["has_features"].to_numpy(dtype=bool) if "has_features" in df.columns else np.ones(len(df), dtype=bool)
    means, stds = feats[has].mean(axis=0), feats[has].std(axis=0)
    stds[stds == 0] = 1
    z = (feats - means) / stds
    z[~has] = 0.0
    norms = np.linalg.norm(z, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    z = z / norms
    np.save(d / "features.npy", z.astype("float32"))
    (d / "catalog_meta.json").write_text(
        json.dumps(
            {
                "similarity_features": FEATURES,
                "feature_means": means.tolist(),
                "feature_stds": stds.tolist(),
                "families": families,
                "stats": {},
            }
        )
    )
    return d


@pytest.fixture(scope="session")
def catalog_dir(tmp_path_factory) -> Path:
    return write_catalog(tmp_path_factory.mktemp("catalog"), _rows())


@pytest.fixture(scope="session")
def catalog(catalog_dir) -> catalog_mod.Catalog:
    cat = catalog_mod.Catalog(catalog_dir)
    catalog_mod.set_catalog(cat)
    return cat


# ----------------------------------------------------------------------------- a catalog with a genre gap

V2 = "gpt-5.4-mini/genre-v2"
NEXT = "gpt-5.4-mini/genre-v9"  # a prompt version no shipped gate names


def gap_rows() -> list[dict]:
    """The fixture catalog with a gap in it, under the real family list.

    Radiohead, Adele, Tarkan and Daft Punk are popular songs the datasets gave no genre (t032 is not
    popular enough to be in the gap); Sezen Aksu's t122 carries only the store label a rebuild copied
    in; t160 is a chart song whose genre is its store label.
    """
    rows = _rows()
    for r in rows:
        r["has_features"] = True
        if r["primary_artist"] in ("Radiohead", "Adele", "Tarkan", "Daft Punk"):
            r["genres"], r["families"] = [], []
            r["popularity"] = 30 if r["id"] == "t032" else 60
    t122 = next(r for r in rows if r["id"] == "t122")
    t122["genres"], t122["families"] = ["Fantezi Pop"], ["pop"]
    chart = dict(t122)
    chart.update(
        id="t160",
        name="Chart song",
        artists=["Chart Singer"],
        artist_ids=["a16"],
        primary_artist="Chart Singer",
        year=2026,
        popularity=80,
        has_features=False,
    )
    rows.append(chart)
    return rows


@pytest.fixture()
def gap_catalog_dir(tmp_path) -> Path:
    return write_catalog(tmp_path / "gap", gap_rows(), families=list(FAMILY_PATTERNS))


def add_labels(db: Path, labels: list[tuple], facts: list[tuple[str, str]] = ()) -> None:
    """Insert genre_labels rows (track, family, source, version, confidence, score) and track_facts rows (track, genre)."""
    from sqlalchemy import create_engine, insert

    engine = create_engine(f"sqlite:///{db}")
    db_mod.Base.metadata.create_all(engine)
    columns = ("track_id", "family", "source", "version", "confidence", "score")
    with engine.begin() as conn:
        if labels:
            conn.execute(insert(db_mod.GenreLabel), [dict(zip(columns, row, strict=True)) for row in labels])
        if facts:
            conn.execute(insert(db_mod.TrackFact), [{"track_id": t, "genre": g, "source": "itunes"} for t, g in facts])
    engine.dispose()


@pytest.fixture()
def gap_db(tmp_path) -> Path:
    """A database with the standard guesses and store labels for the gap catalog."""
    path = tmp_path / "labels.sqlite3"
    labels = [(t, "electronic", "llm", V2, "high", None) for t in ("t140", "t141", "t142")]  # strong
    labels += [(t, "rock", "llm", V2, "high", None) for t in ("t030", "t031", "t032")]  # weak
    labels += [(t, f, "llm", V2, "high", None) for t in ("t130", "t131", "t132") for f in ("pop", "turkish")]
    labels += [("t000", "pop", "llm", V2, "high", None)]  # Queen's sourced rock beats it
    labels += [("t030", "", "llm", NEXT, "low", None), ("t031", "pop", "llm", NEXT, "high", None)]  # unused until listed
    labels += [("t140", "hip hop", "audio-knn", "knn-test", None, 0.9)]  # unused until the snapshot is listed
    facts = [("t071", "Hip-Hop/Rap"), ("t072", "Christian"), ("t000", "Comedy"), ("t001", "Hip-Hop/Rap"), ("t122", "Fantezi Pop")]
    add_labels(path, labels, facts)
    return path


def build_tiers(d: Path, db: Path, monkeypatch, **policy) -> catalog_mod.Catalog:
    """Build the tier file for the catalog in `d` under the policy with `policy` patched in, and load it."""
    import build_genre_tiers

    from caracal import genre_policy

    for name, value in policy.items():
        monkeypatch.setattr(genre_policy, name, value)
    assert build_genre_tiers.build(data=d, db=db, out=d / "genre_tiers.npz") == 0
    return catalog_mod.Catalog(d)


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


def _serve(cat, tmp_path, fake_resolver, fake_previews, monkeypatch):
    from fastapi.testclient import TestClient

    settings = get_settings()
    monkeypatch.setattr(settings, "interpreter", "rules")
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "queue_size", 4)  # the fixture catalog is tiny
    monkeypatch.setattr(settings, "youtube_verify_embeds", False)  # no network in tests
    monkeypatch.setattr(settings, "wildcard_rate", 0.0)  # queues are unseeded here; tests that want one turn it on
    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'test.sqlite3'}")
    deps.set_interpreter(Interpreter(settings, families=cat.families))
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


@pytest.fixture()
def app_client(catalog, tmp_path, fake_resolver, fake_previews, monkeypatch):
    yield from _serve(catalog, tmp_path, fake_resolver, fake_previews, monkeypatch)


@pytest.fixture()
def gap_client(catalog, gap_catalog_dir, gap_db, tmp_path, fake_resolver, fake_previews, monkeypatch):
    """The app serving the gap catalog with its tier file loaded; the session catalog comes back after."""
    gap = build_tiers(gap_catalog_dir, gap_db, monkeypatch)
    catalog_mod.set_catalog(gap)
    try:
        yield from _serve(gap, tmp_path, fake_resolver, fake_previews, monkeypatch)
    finally:
        catalog_mod.set_catalog(catalog)
