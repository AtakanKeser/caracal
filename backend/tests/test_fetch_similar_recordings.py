"""scripts/fetch_similar_recordings.py: ListenBrainz's song-level co-listening, resumable."""

from __future__ import annotations

import json

import fetch_neighbours as fn
import fetch_similar_recordings as fs
import httpx
import pandas as pd


def _http(calls):
    def handle(request: httpx.Request) -> httpx.Response:
        (body,) = json.loads(request.content)
        assert len(body["recording_mbids"]) == 1  # one reference a request: a list's rows come back misattributed
        calls.append(body["recording_mbids"][0])
        assert body["algorithm"] == fs.ALGORITHM
        answer = [
            {"reference_mbid": r, "recording_mbid": f"{r}-near-{k}", "score": 10 - k}
            for r in body["recording_mbids"]
            if not r.startswith("quiet")  # a recording nobody's sessions know
            for k in range(2)
        ]
        return httpx.Response(200, json=answer)

    return httpx.Client(transport=httpx.MockTransport(handle))


def test_recordings_are_asked_one_at_a_time_once_and_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(fn, "MIN_GAP_S", 0.0)
    out, calls = tmp_path / "lb", []
    recordings = ["r1", "r2", "quiet1", "r3", "r4"]
    assert fs.fetch(recordings[:3], out, _http(calls), workers=1, log=lambda s: None) == 3
    assert fs.fetch(recordings, out, _http(calls), workers=1, log=lambda s: None) == 2  # only the new ones
    assert calls == ["r1", "r2", "quiet1", "r3", "r4"]
    manifest = fs.finish(out)
    got = pd.read_parquet(out / "similar_recordings.parquet")
    assert len(got) == 8 and manifest["recordings_asked"] == 5 and manifest["recordings_answered"] == 4


def test_only_records_with_enough_listeners_are_asked_most_listened_first(tmp_path):
    path = tmp_path / "catalog.parquet"
    pd.DataFrame({"canonical_mbid": ["a", "b", "c", "b"], "listeners": [5_000, 90_000, 10, 0]}).to_parquet(path)
    assert fs.catalog_recordings(path, min_listeners=1_000) == ["b", "a"]


def test_a_canonical_recording_stands_for_the_record_that_carries_its_listeners(tmp_path):
    catalog = pd.DataFrame(
        {
            "id": ["mb-a", "mb-a-live", "mb-b", "mb-c"],
            "canonical_mbid": ["a", "a", "b", "c"],
            "listeners": [900, 0, 500, 300],  # a history song's live version carries none
        }
    )
    pd.DataFrame(
        {"reference_mbid": ["a", "a", "b", "x"], "recording_mbid": ["b", "zz", "c", "a"], "score": [9, 8, 7, 6]}
    ).to_parquet(tmp_path / "edges.parquet")
    assert fs.write_song_neighbours(catalog, tmp_path / "edges.parquet", tmp_path) == 2
    got = pd.read_parquet(tmp_path / "recording_neighbours.parquet")
    assert list(zip(got["id"], got["neighbour_id"], strict=True)) == [("mb-a", "mb-b"), ("mb-b", "mb-c")]
