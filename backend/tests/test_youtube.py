from fennec.youtube import VideoCandidate, _iso8601_seconds, pick_best, search_query


def test_pick_best_prefers_official_audio_with_matching_length(catalog):
    track = catalog.get("t000")
    cands = [
        VideoCandidate("a", f"{track.name} karaoke version", 200, "Karaoke"),
        VideoCandidate(
            "b",
            f"{track.primary_artist} - {track.name} (Official Audio)",
            int(track.duration_ms / 1000),
            f"{track.primary_artist} - Topic",
        ),
        VideoCandidate("c", f"{track.name} 1 hour loop", 3600, "Loops"),
        VideoCandidate("d", "totally unrelated video", 30, "Someone"),
    ]
    assert pick_best(track, cands, set()).video_id == "b"
    assert pick_best(track, cands, {"b"}).video_id == "a"
    assert pick_best(track, [], set()) is None


def test_search_query_and_iso_duration(catalog):
    assert search_query(catalog.get("t000")) == "Queen - Queen anthem"
    assert _iso8601_seconds("PT3M45S") == 225
    assert _iso8601_seconds("PT1H2M") == 3720
    assert _iso8601_seconds("garbage") == 0
