"""scripts/fetch_listens.py: ListenBrainz popularity for every canonical recording, resumable."""

from __future__ import annotations

import json

import fetch_listens as fl
import httpx
import pandas as pd
import pytest


@pytest.fixture()
def dump(tmp_path):
    path = tmp_path / "canonical.csv"
    pd.DataFrame({"id": range(25), "recording_mbid": [f"rec-{i:02d}" for i in range(25)], "score": 1}).to_csv(path, index=False)
    return path


def _client(calls, fail=0):
    """Even-numbered recordings have listens; the first `fail` requests are refused."""

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content)["recording_mbids"])
        if len(calls) <= fail:
            return httpx.Response(503, headers={"X-RateLimit-Reset-In": "0"})
        body = []
        for m in calls[-1]:
            n = int(m[-2:])
            listens = n * 10 if n % 2 == 0 and n else None
            body.append({"recording_mbid": m, "total_listen_count": listens, "total_user_count": n if listens else None})
        return httpx.Response(200, json=body, headers={"X-RateLimit-Remaining": "20"})

    return fl.Client(httpx.Client(transport=httpx.MockTransport(handle)), min_interval=0)


def test_a_run_stops_where_told_and_the_next_one_resumes(dump, tmp_path, monkeypatch):
    monkeypatch.setattr(fl.time, "sleep", lambda s: None)
    out, calls = tmp_path / "lb", []
    assert fl.fetch(dump, out, _client(calls), limit=2, size=10) == 2
    assert (out / "popularity.progress").read_text() == "1" and len(calls) == 2
    assert fl.fetch(dump, out, _client(calls), size=10) == 1  # only the last batch is left
    assert [len(c) for c in calls] == [10, 10, 5] and calls[2][0] == "rec-20"
    manifest = fl.finish(out, dump)
    got = pd.read_parquet(out / "popularity.parquet").set_index("recording_mbid")
    # rec-00 has no listens (0 is falsy, like ListenBrainz's null); the other even ones are kept
    assert list(got.index) == [f"rec-{i:02d}" for i in range(2, 25, 2)]
    assert (got.loc["rec-24", "listens"], got.loc["rec-24", "listeners"]) == (240, 24)
    assert manifest["batches"] == 3 and manifest["recordings_with_listens"] == 12


def test_refusals_are_waited_out(dump, tmp_path, monkeypatch):
    monkeypatch.setattr(fl.time, "sleep", lambda s: None)
    calls = []
    assert fl.fetch(dump, tmp_path / "lb", _client(calls, fail=3), limit=1, size=10) == 1
    assert len(calls) == 4  # three refused, the fourth answered


def test_it_gives_up_after_too_many_failures_and_keeps_its_place(dump, tmp_path, monkeypatch):
    monkeypatch.setattr(fl.time, "sleep", lambda s: None)
    out = tmp_path / "lb"
    fl.fetch(dump, out, _client([]), limit=1, size=10)
    with pytest.raises(SystemExit, match="resume"):
        fl.fetch(dump, out, _client([], fail=10**6), size=10)
    assert (out / "popularity.progress").read_text() == "0"
