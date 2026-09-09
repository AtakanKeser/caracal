"""The chart fetcher: how a chart position becomes a popularity, and how runs accumulate."""

from datetime import date

from fetch_new_releases import FLOOR_POP, MAX_POP, merge_runs, popularity_for


def _row(tid: str, popularity: int, **extra) -> dict:
    row = {
        "id": f"it{tid}",
        "name": f"song {tid}",
        "artists": ["Someone"],
        "primary_artist": "Someone",
        "year": 2026,
        "popularity": popularity,
        "duration_ms": 180_000,
        "explicit": False,
        "genres": ["Pop"],
        "preview_url": "https://example.test/p.m4a",
        "best_rank": 1,
        "markets": ["tr"],
    }
    row.update(extra)
    return row


def test_chart_position_lands_inside_the_datasets_top_band():
    assert popularity_for(1, 100) == 85  # a country's number one: top tier, not above every song ever
    assert popularity_for(100, 100) == 50
    assert popularity_for(1, 1) == 85
    assert popularity_for(1, 100, markets=3) == 91  # charting in several countries counts for more
    assert popularity_for(1, 100, markets=20) == MAX_POP


def test_songs_that_leave_the_charts_stay_and_fade():
    day0 = date(2026, 9, 9)
    first = merge_runs([], {"1": _row("1", 85), "2": _row("2", 60)}, day0)
    assert [r["id"] for r in first] == ["it1", "it2"]
    assert all(r["first_seen"] == r["last_seen"] == "2026-09-09" for r in first)

    # five weeks later only song 2 still charts, higher than before and in another country
    later = merge_runs(first, {"2": _row("2", 70, markets=["us"], name="song 2 (remix)")}, date(2026, 10, 14))
    by_id = {r["id"]: r for r in later}
    assert by_id["it1"]["popularity"] == 85 - 2 * 5 and by_id["it1"]["last_seen"] == "2026-09-09"
    assert by_id["it2"]["popularity"] == by_id["it2"]["peak_popularity"] == 70
    assert by_id["it2"]["markets"] == ["tr", "us"] and by_id["it2"]["name"] == "song 2 (remix)"
    assert by_id["it2"]["first_seen"] == "2026-09-09" and by_id["it2"]["last_seen"] == "2026-10-14"


def test_fading_stops_at_the_floor():
    old = [_row("1", 55, first_seen="2025-01-01", last_seen="2025-01-01", peak_popularity=55)]
    (row,) = merge_runs(old, {}, date(2026, 9, 9))
    assert row["popularity"] == FLOOR_POP


def test_files_written_before_history_was_kept_are_upgraded():
    (row,) = merge_runs([_row("1", 90)], {}, date(2026, 9, 9))
    assert row["peak_popularity"] == row["popularity"] == 90
    assert row["first_seen"] == row["last_seen"] == "2026-09-09"
