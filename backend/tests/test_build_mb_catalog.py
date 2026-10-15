"""scripts/build_mb_catalog.py: the catalog rebuilt from MusicBrainz, ListenBrainz and Wikidata."""

from __future__ import annotations

import io
import json
import sqlite3
import tarfile

import build_mb_catalog as b
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from caracal.versions import rg_bit, work_bit

FAMILIES = ["pop", "rock", "turkish", "latin", "hip hop"]
MEMBER = "dump/canonical/canonical_recording_redirect.csv"


def _canonical(path):
    rows = [
        # recording, credit, artist ids, title
        ("burn-live", "Papa Roach", "a-pr", "Burn"),  # a live take the dump made canonical
        ("bohemian", "Queen", "a-queen", "Bohemian Rhapsody"),
        ("under", "Queen & David Bowie", "a-queen,a-bowie", "Under Pressure"),
        ("sg", "Simon & Garfunkel", "a-sg", "Mrs. Robinson"),
        ("tutti", "Queen", "a-queen", "Tutti Frutti"),  # few listeners, but in a listener's history
        ("obscure", "Nobody", "a-nobody", "Unheard"),  # few listeners, in no history
        ("simarik", "Tarkan", "a-tarkan", "Şımarık"),
        ("mujer", "Rata Blanca", "a-rb", "Mujer amante (en vivo)"),  # live by its title alone
    ]
    pd.DataFrame(
        {
            "id": range(len(rows)),
            "artist_credit_id": range(len(rows)),
            "artist_mbids": [r[2] for r in rows],
            "artist_credit_name": [r[1] for r in rows],
            "release_mbid": [f"rel-{r[0]}" for r in rows],
            "release_name": ["Album"] * len(rows),
            "recording_mbid": [r[0] for r in rows],
            "recording_name": [r[3] for r in rows],
            "combined_lookup": ["x"] * len(rows),
            "score": range(len(rows)),
        }
    ).to_csv(path, index=False)


def _archive(path):
    text = "recording_mbid,canonical_recording_mbid,canonical_release_mbid\n"
    text += "burn-studio,burn-live,rel-burn-live\ntutti-live,tutti,rel-tutti\nboh-copy,bohemian,rel-bohemian\n"
    with tarfile.open(path, "w") as tar:
        info = tarfile.TarInfo(MEMBER)
        info.size = len(text.encode())
        tar.addfile(info, io.BytesIO(text.encode()))


FACTS = [
    # recording, first_date, first_release, official, releases, rg_flags, work_flags, length, comment, language
    ("burn-live", 20170519, 20170519, 4, 4, rg_bit("live"), work_bit("live"), 243000, "live, 2015-01-23", "eng"),
    ("burn-studio", 20100830, 20100830, 8, 10, 0, 0, 206000, "", "eng"),
    ("bohemian", 19750000, 19750000, 300, 353, 0, 0, 355000, "", "eng"),
    ("boh-copy", 19741000, 0, 0, 1, 0, 0, 354000, "", "eng"),  # dated only by a bootleg
    ("under", 19811026, 19811026, 50, 60, 0, 0, 248000, "", "eng"),
    ("sg", 19680000, 19680000, 40, 45, 0, 0, 244000, "", "eng"),
    ("tutti", 19860000, 19860000, 3, 3, 0, 0, 180000, "", "eng"),
    ("tutti-live", 19920000, 19920000, 2, 2, rg_bit("live"), 0, 204000, "live, 1986-07-12: Wembley", "eng"),
    ("obscure", 20200000, 20200000, 1, 1, 0, 0, 100000, "", "eng"),
    ("simarik", 19970000, 19970000, 20, 25, 0, 0, 230000, "", "tur"),
    ("mujer", 19970000, 19970000, 5, 5, 0, 0, 330000, "", "spa"),
]


@pytest.fixture()
def sources(tmp_path):
    _canonical(tmp_path / "canonical.csv")
    _archive(tmp_path / "canonical.tar")
    cols = [
        "recording_mbid",
        "first_date",
        "first_release",
        "official",
        "releases",
        "rg_flags",
        "work_flags",
        "length_ms",
        "comment",
        "language",
    ]
    facts = pd.DataFrame(FACTS, columns=cols)
    facts["first_official"], facts["language_share"], facts["video"] = facts["first_release"], 100, False
    facts.to_parquet(tmp_path / "facts.parquet", index=False)
    names = {"eng": "English", "tur": "Turkish", "spa": "Spanish"}
    (tmp_path / "facts.json").write_text(json.dumps({"languages": {c: {"name": n} for c, n in names.items()}}))
    pd.DataFrame(
        {
            "recording_mbid": ["burn-live", "bohemian", "under", "sg", "tutti", "obscure", "simarik", "mujer"],
            "listens": [5000, 900000, 400000, 50000, 10, 5, 30000, 900],
            "listeners": [800, 100000, 50000, 9000, 1, 1, 4000, 70],
        }
    ).to_parquet(tmp_path / "popularity.parquet", index=False)
    pq.write_table(
        pa.table(
            {
                "artist_mbid": ["a-queen", "a-tarkan", "a-pr", "a-sg"],
                "genres": [["Q1", "Q2"], ["Q1"], ["Q2"], []],
                "countries": [["Q145"], ["Q43"], ["Q30"], ["Q884"]],  # Simon & Garfunkel made Korean, for the test
            }
        ),
        tmp_path / "artists.parquet",
    )
    pq.write_table(
        pa.table({"qid": ["Q1", "Q2"], "label": ["pop music", "rock music"], "parents": [[], []]}), tmp_path / "genres.parquet"
    )
    pd.DataFrame(
        {
            "track_id": ["old-tutti-live", "old-boh", "old-review"],
            "recording_mbid": ["tutti", "bohemian", "obscure"],
            "version": ["live", "", ""],
            "record_version": ["live", "original", "original"],
            "certain": [True, True, False],  # an uncertain match moves nothing
        }
    ).to_csv(tmp_path / "matches.csv", index=False)
    return b.Sources(
        dump=tmp_path / "canonical.csv",
        archive=tmp_path / "canonical.tar",
        redirect=MEMBER,
        facts=tmp_path / "facts.parquet",
        popularity=tmp_path / "popularity.parquet",
        artists=tmp_path / "artists.parquet",
        genres=tmp_path / "genres.parquet",
        matches=tmp_path / "matches.csv",
        neighbours=tmp_path / "neighbours.parquet",  # none: the build leaves the co-listening file out
        families=FAMILIES,
    )


def _build(sources, tmp_path):
    out = tmp_path / "mb"
    stats = b.build(sources, out, min_listeners=3, log=lambda s: None)
    return pd.read_parquet(out / "catalog.parquet").set_index("canonical_mbid"), out, stats


def test_a_group_is_given_its_original_version_and_dated_by_it(sources, tmp_path):
    cat, _, _ = _build(sources, tmp_path)
    burn = cat.loc["burn-live"]
    # the canonical recording is a 2015 live take; the record is the studio one folded into it
    assert (burn["version"], burn["recording_mbid"], burn["year"], burn["duration_ms"]) == (
        "original",
        "burn-studio",
        2010,
        206000,
    )
    boh = cat.loc["bohemian"]
    assert (boh["year"], boh["date_precision"]) == (1975, "year")  # the bootleg's 1974 does not count


def test_the_scope_is_listeners_and_history(sources, tmp_path):
    cat, out, stats = _build(sources, tmp_path)
    assert "obscure" not in cat.index  # one listener, and nobody of ours played it
    tutti = cat[cat.index == "tutti"].set_index("version")
    assert set(tutti.index) == {"original", "live"}  # the history adds the live version its title named
    assert tutti.loc["live", "listeners"] == 0 and not tutti.loc["live", "pop_known"]  # not the song's count
    remap = pd.read_parquet(out / "id_remap.parquet").set_index("track_id")
    assert remap.loc["old-tutti-live", "id"] == b.record_id("tutti", "live") and remap["in_catalog"].all()
    assert "old-review" not in remap.index
    assert stats["history_in_catalog"] == 1.0


def test_fields_come_from_their_sources(sources, tmp_path):
    cat, out, _ = _build(sources, tmp_path)
    fam = {f: 1 << i for i, f in enumerate(FAMILIES)}
    under = cat.loc["under"]
    assert under["artists"].split(b.SEP) == ["Queen", "David Bowie"] and under["primary_artist"] == "Queen"
    assert cat.loc["sg", "artists"] == "Simon & Garfunkel"  # one artist credited: one name
    # an English tracklist names no region; the artist's country does (K-pop's case)
    assert (cat.loc["sg", "language_code"], cat.loc["sg", "region"]) == ("eng", "korean")
    assert cat.loc["bohemian", "region"] == ""  # the United Kingdom names none
    assert under["family_bits"] == fam["pop"] | fam["rock"]  # Queen's genres; Bowie is not in Wikidata here
    assert cat.loc["mujer", "version"] == "live"  # the title says so where no comment does
    sim = cat.loc["simarik"]
    assert sim["family_bits"] == fam["pop"] | fam["turkish"] and (sim["language_code"], sim["region"]) == ("tur", "turkish")
    assert sim["language"] == "Turkish"  # the name the app's language filter reads
    assert not cat["explicit_known"].any() and not cat["has_features"].any()
    assert cat.loc["simarik", "known"] and not cat.loc["sg", "known"]  # a year and a family; Simon & Garfunkel has no family here
    assert cat.loc["bohemian", "popularity"] > cat.loc["sg", "popularity"] > 0
    # each language's most listened song is at the top of its own scale, whatever the others' counts
    assert cat.loc["simarik", "popularity"] == cat.loc["mujer", "popularity"] == 100
    assert cat.loc["simarik", "popularity_global"] < cat.loc["bohemian", "popularity_global"] == 100
    assert cat.loc["bohemian", "genres"].split(b.SEP) == ["pop music", "rock music"]
    assert list(cat["listeners"]) == sorted(cat["listeners"], reverse=True)  # the most listened first
    with sqlite3.connect(out / "search.sqlite") as conn:
        hit = conn.execute("SELECT rowid FROM tracks WHERE tracks MATCH 'rhapsody'").fetchall()
    assert [cat.iloc[i]["name"] for (i,) in hit] == ["Bohemian Rhapsody"]


def test_a_language_floor_keeps_each_language_s_most_listened(sources, tmp_path):
    pop = b.read_popularity(sources.popularity).set_index("recording_mbid")
    # "mujer" (Spanish, 70 listeners) and "simarik" (Turkish, 4,000) lead their languages
    assert b.language_floor(pop, sources.facts, floor=1, at_least=2) >= {"mujer", "simarik", "bohemian"}
    cat = b.build(sources, tmp_path / "high", min_listeners=10**6, log=lambda s: None, floor=1, other_min=10**6)
    assert cat["language_floor_added"] == 3  # the English, Spanish and Turkish leaders; no threshold kept any


def test_a_record_takes_the_year_of_an_earlier_namesake_that_is_the_same_song():
    rows = [  # primary artist, title, year, length, version
        ("Pink Floyd", "Breathe (in the Air)", 2023, 165_000, "original"),  # a remaster, 3.7 s shorter
        ("Pink Floyd", "Breathe", 1973, 168_720, "original"),
        ("Pink Floyd", "Breathe", 1988, 300_000, "live"),  # another version: its own year
        ("Smashing Pumpkins", "Today", 2023, 0, "original"),  # no length: the whole title agrees
        ("The Smashing Pumpkins", "Today", 1993, 194_000, "original"),
        ("Smashing Pumpkins", "Today (remastered)", 2011, 0, "original"),  # no length, another title
        ("Band", "Intro", 2015, 60_000, "original"),  # too common a title to say
        ("Band", "Intro", 2010, 61_000, "original"),
        ("Singer", "Song", 0, 200_000, "original"),  # no year: the namesake's
        ("Singer", "Song", 1999, 201_000, "original"),
        ("Other", "Other Song", 2020, 200_000, "original"),  # ten seconds longer: another take
        ("Other", "Other Song", 2010, 210_000, "original"),
    ]
    catalog = pd.DataFrame(rows, columns=["primary_artist", "name", "year", "duration_ms", "version"])
    catalog["year"] = catalog["year"].astype("int32")
    assert b.namesake_years(catalog).tolist() == [1973, 1973, 1988, 1993, 1993, 2011, 2015, 2010, 1999, 1999, 2020, 2010]


def test_a_language_other_than_english_has_a_lower_threshold(sources, tmp_path):
    pop = b.read_popularity(sources.popularity).set_index("recording_mbid")
    # "mujer" (Spanish, 70 listeners) clears 50 for other languages; "sg" (English, 9,000) does not clear 10,000
    above, _ = b.scope_sets(pop, sources.facts, min_listeners=10_000, other_min=50, floor=0)
    assert above == {"bohemian", "under", "simarik", "mujer"}


def test_every_version_and_namesake_of_a_song_shares_its_key():
    catalog = pd.DataFrame(
        {
            "primary_artist": ["Pink Floyd", "Pink Floyd", "The Smashing Pumpkins", "Smashing Pumpkins", "Pink Floyd"],
            "name": ["Breathe", "Breathe (in the Air)", "Today", "Today - Live", "Time"],
        }
    )
    keys = b.song_keys(b.song_parts(catalog)).tolist()
    assert keys[0] == keys[1] and keys[2] == keys[3] and len(set(keys)) == 3


def test_the_neighbours_kept_are_those_between_the_catalog_s_artists(tmp_path):
    catalog = pd.DataFrame({"artist_mbids": ["a1", "a2\x1fa3"]})
    pd.DataFrame(
        {"artist_mbid": ["a1", "a1", "a2", "x"], "neighbour_mbid": ["a2", "x", "a3", "a1"], "score": [9, 8, 7, 6]}
    ).to_parquet(tmp_path / "all.parquet", index=False)
    assert b.write_neighbours(catalog, tmp_path / "all.parquet", tmp_path) == 2
    kept = pd.read_parquet(tmp_path / "artist_neighbours.parquet")
    assert list(zip(kept["artist_mbid"], kept["neighbour_mbid"], strict=True)) == [("a1", "a2"), ("a2", "a3")]
