"""scripts/fetch_neighbours.py: ListenBrainz co-listening neighbours, resumable."""

from __future__ import annotations

import json

import fetch_neighbours as fn
import httpx
import pandas as pd


def _http(calls):
    def handle(request: httpx.Request) -> httpx.Response:
        (body,) = json.loads(request.content)
        assert len(body["artist_mbids"]) == 1  # one reference a request: a list's rows come back misattributed
        calls.append(body["artist_mbids"][0])
        assert body["algorithm"] == fn.ALGORITHM
        answer = [
            {"reference_mbid": a, "artist_mbid": f"{a}-friend-{k}", "score": 10 - k}
            for a in body["artist_mbids"]
            if not a.startswith("quiet")  # an artist nobody's sessions know
            for k in range(2)
        ]
        return httpx.Response(200, json=answer)

    return httpx.Client(transport=httpx.MockTransport(handle))


def test_neighbours_are_asked_one_artist_at_a_time_once_and_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(fn, "MIN_GAP_S", 0.0)
    out, calls = tmp_path / "lb", []
    artists = ["a1", "a2", "quiet1", "a3", "a4"]
    assert fn.fetch(artists[:3], out, _http(calls), workers=1, log=lambda s: None) == 3
    assert fn.fetch(artists, out, _http(calls), workers=1, log=lambda s: None) == 2  # only the new ones
    assert calls == ["a1", "a2", "quiet1", "a3", "a4"]
    manifest = fn.finish(out)
    got = pd.read_parquet(out / "artist_neighbours.parquet")
    assert len(got) == 8 and set(got["artist_mbid"]) == {"a1", "a2", "a3", "a4"}
    assert manifest["artists_asked"] == 5 and manifest["artists_answered"] == 4


def test_the_catalog_s_artists_come_most_listened_first(tmp_path):
    path = tmp_path / "catalog.parquet"
    pd.DataFrame({"artist_mbids": ["b\x1fc", "a", "c"], "listeners": [5, 9, 1]}).to_parquet(path)
    assert fn.catalog_artists(path) == ["a", "b", "c"]


def test_a_row_naming_another_artist_is_not_taken_for_the_one_asked(monkeypatch):
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"reference_mbid": "other", "artist_mbid": "x", "score": 1}])

    assert fn.ask_one(httpx.Client(transport=httpx.MockTransport(handle)), fn.API, "artist_mbids", "a1") == []
