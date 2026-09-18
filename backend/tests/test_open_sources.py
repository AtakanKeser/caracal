"""The one piece of the open-sources probe the catalog rebuild will reuse as it is: which release group
stands for a recording."""

from __future__ import annotations

from probe_open_sources import pick_release_group


def _rel(rg_id: str, primary: str, date: str, secondary: list[str] | None = None) -> dict:
    return {
        "release-group": {"id": rg_id, "primary-type": primary, "first-release-date": date, "secondary-types": secondary or []}
    }


def test_the_earliest_studio_release_group_stands_for_the_recording():
    rec = {
        "releases": [
            _rel("best-of", "Album", "1981-01-01", ["Compilation"]),
            _rel("live", "Album", "1979-06-01", ["Live"]),
            _rel("album", "Album", "1975-11-21"),
            _rel("single", "Single", "1975-10-31"),
            _rel("odd", "Other", "1970-01-01"),
        ]
    }
    assert pick_release_group(rec) == "single"  # earliest of album / single / EP; compilations and live left out


def test_undated_groups_lose_to_dated_ones_and_nothing_usable_is_none():
    assert pick_release_group({"releases": [_rel("undated", "Album", ""), _rel("dated", "EP", "2001")]}) == "dated"
    assert pick_release_group({"releases": [_rel("c", "Album", "2000", ["Compilation"])]}) is None
    assert pick_release_group({}) is None
