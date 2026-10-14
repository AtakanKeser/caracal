"""scripts/extract_mb_recordings.py: the MusicBrainz export reduced to facts per recording."""

from __future__ import annotations

import io
import sys
import tarfile

import extract_mb_recordings as ex
import pandas as pd
import pytest

from caracal.versions import Facts, only_on, rg_bit, work_bit

T = "2026-01-01 00:00:00+00"
# one row per line, columns in CreateTables.sql order, \N for NULL
TABLES = {
    "link_attribute_type": [
        f"1\t\\N\t1\t0\tgid-live\tlive\t\t{T}",
        f"2\t\\N\t2\t0\tgid-cover\tcover\t\t{T}",
        f"3\t\\N\t3\t0\tgid-guitar\tguitar\t\t{T}",
    ],
    "l_recording_work": [f"1\t10\t3\t100\t0\t{T}\t0\t\t", f"2\t11\t1\t100\t0\t{T}\t0\t\t"],
    "link_attribute": [f"10\t1\t{T}", f"11\t2\t{T}", f"11\t3\t{T}"],
    "medium": [f"{i}\t{i}\t1\t1\t\t0\t{T}\t1\tmed-{i}" for i in (1, 2, 3, 4)],
    "recording": [
        f"1\trec-studio\tSong\t1\t354000\t\t0\t{T}\tf",
        f"2\trec-reissue\tSong\t1\t355000\t\t0\t{T}\tf",
        f"3\trec-live\tSong\t1\t400000\t\t0\t{T}\tf",
        f"4\trec-demo\tSong\t1\t\\N\tdemo\t0\t{T}\tf",
        f"5\trec-odd\tOdd\t1\t1000\twith\\\\ a backslash\t0\t{T}\tf",
        f"6\trec-alone\tLonely\t1\t2000\t\t0\t{T}\tt",
    ],
    # the album and the compilation are in English, the live album in Turkish, the bootleg in several languages
    "release": [
        f"{i}\trel-{i}\tName\t1\t{i}\t{status}\t\\N\t{language}\t\\N\t\t\t0\t-1\t{T}"
        for i, status, language in ((1, 1, 2), (2, 1, 2), (3, 1, 1), (4, 3, 3))
    ],
    "language": [
        "1\ttur\ttur\ttr\tTurkish\t2\ttur",
        "2\teng\teng\ten\tEnglish\t2\teng",
        "3\tmul\tmul\t\\N\tMultiple Languages\t1\tmul",
    ],
    "release_country": [
        "1\t222\t1975\t10\t31",
        "1\t81\t1975\t11\t\\N",
        "2\t222\t2004\t\\N\t\\N",
        "3\t222\t1979\t6\t1",
        "4\t222\t1974\t\\N\t\\N",
    ],
    "release_group_secondary_type": ["1\tCompilation\t\\N\t0\t\tg1", "6\tLive\t\\N\t0\t\tg6"],
    "release_group_secondary_type_join": [f"2\t1\t{T}", f"3\t6\t{T}"],
    "release_status": ["1\tOfficial\t\\N\t0\t\tgs1", "3\tBootleg\t\\N\t0\t\tgs3"],
    "release_unknown_country": ["2\t2003\t\\N\t\\N"],
    "track": [
        f"{i}\ttr-{i}\t{rec}\t{med}\t1\t1\tSong\t1\t1000\t0\t{T}\tf"
        for i, (rec, med) in enumerate(((1, 1), (2, 2), (3, 3), (1, 4), (4, 4), (3, 2)), start=1)
    ],
}


def _tar(path, order, compression=""):
    with tarfile.open(path, f"w:{compression}" if compression else "w") as tar:
        for name, text in [
            ("TIMESTAMP", "2026-10-11 14:34:01.000+00"),
            *[(f"mbdump/{t}", "\n".join(TABLES[t]) + "\n") for t in order],
        ]:
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def _facts(tmp_path, order, compression=""):
    src = _tar(tmp_path / ("export.tar" + (".bz2" if compression else "")), order, compression)
    out = tmp_path / "facts.parquet"
    sys_argv = sys.argv
    sys.argv = ["extract_mb_recordings.py", "--path", str(src), "--out", str(out)]
    try:
        assert ex.main() == 0
    finally:
        sys.argv = sys_argv
    df = pd.read_parquet(out).set_index("recording_mbid")
    return df, out


def test_each_recording_gets_its_earliest_releases_and_where_it_appears(tmp_path):
    df, out = _facts(tmp_path, sorted(TABLES))  # the export's own, alphabetical order
    studio, reissue, live, demo = (df.loc[k] for k in ("rec-studio", "rec-reissue", "rec-live", "rec-demo"))
    # the bootleg came first; the earliest release proper is the album, on its earliest day
    assert (studio.first_date, studio.first_release, studio.first_official) == (19740000, 19751031, 19751031)
    assert (studio.releases, studio.official) == (2, 1)
    assert reissue.first_date == reissue.first_official == 20030000  # the earlier of its two release events
    assert live.first_date == 19790601 and demo.first_official == demo.first_release == 0 and demo.length_ms == 0
    # the live take is on a live album and on a compilation, so it is not "only on live albums"
    assert live.rg_flags & rg_bit("live") and not only_on(live.rg_flags, "live")
    assert only_on(reissue.rg_flags, "compilation") and not studio.rg_flags & rg_bit("live")
    assert live.work_flags == work_bit("live") and studio.work_flags == work_bit("cover")  # the guitar is not one
    assert df.loc["rec-odd", "comment"] == "with\\ a backslash"  # COPY's escaped backslash, read back as one
    assert df.loc["rec-alone", "video"] and df.loc["rec-alone", "releases"] == 0
    # the most common tracklist language; "several languages" says none, and a tie goes to the lower id
    assert (studio.language, studio.language_share) == ("eng", 100)
    assert (live.language, live.language_share) == ("tur", 50)
    assert (demo.language, df.loc["rec-alone", "language"]) == ("", "")
    assert (out.with_suffix(".json")).exists() and not list(tmp_path.glob("*.tmp"))


def test_the_order_of_the_tables_does_not_matter(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    first, _ = _facts(tmp_path / "a", sorted(TABLES))
    second, _ = _facts(tmp_path / "b", ["track", *sorted(set(TABLES) - {"track"}, reverse=True)])  # tracks wait
    pd.testing.assert_frame_equal(first.sort_index(), second.sort_index())


def test_a_compressed_export_streams_through_bzip2(tmp_path):
    df, _ = _facts(tmp_path, sorted(TABLES), compression="bz2")
    assert df.loc["rec-studio", "first_official"] == 19751031 and len(df) == 6


def test_a_missing_table_stops_the_run(tmp_path):
    with pytest.raises(SystemExit, match="missing"):
        _facts(tmp_path, sorted(set(TABLES) - {"release_status"}))


def test_facts_read_back_as_versions():
    assert Facts(comment="live, 1991-05-17: Seattle").version == "live"
    assert Facts(work_flags=work_bit("cover")).version == "original"
