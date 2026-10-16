"""scripts/extract_mb_links.py: YouTube and Apple Music links from the MusicBrainz export."""

from __future__ import annotations

import io
import sys
import tarfile

import extract_mb_links as ex
import pandas as pd
import pytest

T = "2026-01-01 00:00:00+00"
URLS = {
    1: "https://www.youtube.com/watch?feature=share&v=dQw4w9WgXcQ",
    2: "https://youtu.be/9bZkp7q19f0",
    3: "https://www.youtube.com/channel/UCuAXFkgsw1L7xaCfnd5JJOw",  # a channel: no video to play
    4: "https://music.apple.com/us/album/thriller/269572838?i=269573364",
    5: "https://itunes.apple.com/tr/album/simarik/id1442365713",
    6: "https://open.spotify.com/track/7xGfFoTpQ2E7fRF5lN10tr",  # not a source here
    7: "https://music.apple.com/us/song/beat-it/269573365",
}
# one row per line, columns in CreateTables.sql order
TABLES = {
    "l_recording_url": [
        f"{i}\t{link}\t{rec}\t{url}\t0\t{T}\t0\t\t"
        for i, (link, rec, url) in enumerate([(10, 1, 1), (10, 2, 2), (10, 1, 3), (11, 1, 4), (11, 2, 6), (11, 2, 7)], start=1)
    ],
    "l_release_url": [f"1\t12\t1\t5\t0\t{T}\t0\t\t"],
    "link": [
        f"10\t1\t\\N\t\\N\t\\N\t\\N\t\\N\t\\N\t0\t{T}\tf",
        f"11\t2\t\\N\t\\N\t\\N\t\\N\t\\N\t\\N\t0\t{T}\tf",
        f"12\t2\t\\N\t\\N\t\\N\t\\N\t\\N\t\\N\t0\t{T}\tf",
    ],
    "link_type": ["1\t\\N\t0\tgid1\trecording\turl\tfree streaming\t", "2\t\\N\t0\tgid2\trecording\turl\tstreaming\t"],
    "recording": [
        f"1\trec-one\tSong\t1\t1000\t\t0\t{T}\tf",
        f"2\trec-two\tOther\t1\t1000\t\t0\t{T}\tf",
        f"3\trec-none\tNone\t1\t1000\t\t0\t{T}\tf",
    ],
    "release": [f"1\trel-one\tAlbum\t1\t1\t1\t\\N\t1\t\\N\t\t\t0\t-1\t{T}"],
    "url": [f"{i}\tgid-url-{i}\t{u}\t0\t{T}" for i, u in URLS.items()],
}


def _tar(path, order):
    with tarfile.open(path, "w") as tar:
        for name in order:
            data = ("\n".join(TABLES[name]) + "\n").encode()
            info = tarfile.TarInfo(f"mbdump/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def test_the_links_are_read_into_videos_and_apple_ids(tmp_path):
    src = _tar(tmp_path / "export.tar", sorted(TABLES))
    argv, sys.argv = sys.argv, ["extract_mb_links.py", "--path", str(src), "--out", str(tmp_path / "out")]
    try:
        assert ex.main() == 0
    finally:
        sys.argv = argv
    rec = pd.read_parquet(tmp_path / "out" / "recording_links.parquet")
    got = sorted(zip(rec["recording_mbid"], rec["site"], rec["key"], rec["link_type"], strict=True))
    assert got == [
        ("rec-one", "apple_music", "song:269573364", "streaming"),
        ("rec-one", "youtube", "dQw4w9WgXcQ", "free streaming"),
        ("rec-two", "apple_music", "song:269573365", "streaming"),
        ("rec-two", "youtube", "9bZkp7q19f0", "free streaming"),
    ]  # the channel and the Spotify page are not playable links here
    rel = pd.read_parquet(tmp_path / "out" / "release_links.parquet")
    assert list(zip(rel["release_mbid"], rel["key"], strict=True)) == [("rel-one", "album:1442365713")]


def test_a_table_before_the_links_stops_the_run(tmp_path):
    src = _tar(tmp_path / "export.tar", ["url", *sorted(set(TABLES) - {"url"})])
    argv, sys.argv = sys.argv, ["extract_mb_links.py", "--path", str(src), "--out", str(tmp_path / "out")]
    try:
        with pytest.raises(SystemExit, match="came before the link tables"):
            ex.main()
    finally:
        sys.argv = argv


def test_urls_name_their_site_and_key():
    assert ex.site_and_key("https://www.youtube.com/embed/dQw4w9WgXcQ?start=3") == ("youtube", "dQw4w9WgXcQ")
    assert ex.site_and_key("https://music.apple.com/gb/album/1989/1440935467") == ("apple_music", "album:1440935467")
    assert ex.site_and_key("https://www.youtube.com/playlist?list=PL123") is None
