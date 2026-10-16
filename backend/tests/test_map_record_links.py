"""scripts/map_record_links.py: playable links onto the records they play."""

from __future__ import annotations

import map_record_links as m
import pandas as pd
from build_mb_catalog import record_id


def test_a_link_goes_to_the_record_of_its_own_recording_s_version():
    catalog = pd.DataFrame(
        {
            "id": [record_id("c1", "original"), record_id("c1", "live"), record_id("c2", "live")],
            "canonical_mbid": ["c1", "c1", "c2"],
            "name": ["Song", "Song", "Other (en vivo)"],  # c2's title names its version
            "release_mbid": ["rel-1", "rel-2", "rel-3"],
        }
    )
    groups = pd.DataFrame({"canonical": ["c1", "c1", "c1", "c2"], "recording_mbid": ["c1", "r-live", "r-demo", "c2"]})
    facts = pd.DataFrame(
        {
            "recording_mbid": ["c1", "r-live", "r-demo", "c2"],
            "comment": ["", "live, 1986", "demo", ""],
            "work_flags": [0, 0, 0, 0],
            "rg_flags": [0, 0, 0, 0],
        }
    )
    links = pd.DataFrame(
        {
            "recording_mbid": ["c1", "r-live", "r-demo", "c2", "elsewhere"],
            "site": ["youtube"] * 5,
            "key": ["studio-vid", "live-vid", "demo-vid", "c2-vid", "x"],
            "link_type": ["free streaming"] * 5,
        }
    )
    got = m.record_links(catalog, groups, facts, links)
    pairs = set(zip(got["id"], got["key"], strict=True))
    assert pairs == {
        (record_id("c1", "original"), "studio-vid"),
        (record_id("c1", "live"), "live-vid"),
        (record_id("c2", "live"), "c2-vid"),  # live by its group's title
    }  # the demo has no record of its own, and a link elsewhere belongs to none


def test_a_release_link_goes_to_the_records_on_that_release():
    catalog = pd.DataFrame({"id": ["mb-a", "mb-b"], "release_mbid": ["rel-1", "rel-2"]})
    links = pd.DataFrame(
        {
            "release_mbid": ["rel-1", "rel-9"],
            "site": ["apple_music"] * 2,
            "key": ["album:1", "album:9"],
            "link_type": ["streaming"] * 2,
        }
    )
    got = m.release_links(catalog, links)
    assert list(zip(got["id"], got["key"], got["via"], strict=True)) == [("mb-a", "album:1", "release")]
