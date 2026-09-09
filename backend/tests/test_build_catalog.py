from build_catalog import families_for, parse_list


def test_parse_list_handles_python_literals_and_garbage():
    assert parse_list("['Queen']") == ["Queen"]
    assert parse_list("['Louis Armstrong', 'Earl Hines']") == ["Louis Armstrong", "Earl Hines"]
    assert parse_list("") == []
    assert parse_list(None) == []
    assert parse_list("[broken") == ["broken"]


def test_families_map_subgenres_to_coarse_buckets():
    assert "hip hop" in families_for(["southern hip hop", "trap"])
    assert "pop" in families_for(["dance pop"])
    assert "pop" in families_for(["synthpop"])
    assert "electronic" in families_for(["tech house"])
    assert "turkish" in families_for(["turkish pop"])
    assert families_for(["turkish pop"]) == ["pop", "turkish"]
    assert families_for([]) == []
    # "trap" must not be misread as "rap" inside other words, and "pop" must not match "popular"
    assert "hip hop" not in families_for(["poptimism"])


def test_new_releases_load_without_audio_features(tmp_path):
    """Chart songs come with a year and a genre but no audio features, and must say so."""
    import json

    import pandas as pd
    from build_catalog import load_new_releases

    path = tmp_path / "new_releases.json"
    path.write_text(
        json.dumps(
            [
                {
                    "id": "it1",
                    "name": "Sebebi Yar",
                    "artists": ["BLOK3"],
                    "primary_artist": "BLOK3",
                    "year": 2026,
                    "popularity": 100,
                    "duration_ms": 186000,
                    "explicit": False,
                    "genres": ["Turkish Hip-Hop/Rap"],
                    "preview_url": "https://example.test/a.m4a",
                    "markets": ["tr"],
                },
                {
                    "id": "it2",
                    "name": "No Genre",
                    "artists": ["Nobody"],
                    "primary_artist": "Nobody",
                    "year": 0,
                    "popularity": 60,
                    "duration_ms": 1000,
                    "explicit": False,
                    "genres": [],
                    "preview_url": "",
                    "markets": ["us"],
                },
            ]
        )
    )
    df = load_new_releases(path, {})
    assert list(df["id"]) == ["it1", "it2"]
    assert not df["has_features"].any()
    assert pd.isna(df["energy"]).all()  # no features at all, not zeros pretending to be features
    assert list(df["known"]) == [True, False]  # a year and a genre is what "known" means
    assert list(df["key"]) == [-1, -1]


def test_new_releases_loader_is_quiet_when_there_is_nothing(tmp_path):
    from build_catalog import load_new_releases

    assert load_new_releases(tmp_path / "missing.json", {}) is None
    empty = tmp_path / "empty.json"
    empty.write_text("[]")
    assert load_new_releases(empty, {}) is None


def test_track_facts_fill_gaps_and_only_ever_promote(tmp_path):
    """What a store told us while resolving a preview fills the blanks the datasets left."""
    import sqlite3

    import pandas as pd
    from build_catalog import apply_track_facts

    db = tmp_path / "caracal.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE track_facts (track_id TEXT PRIMARY KEY, year INT, genre TEXT, explicit INT)")
        conn.executemany(
            "INSERT INTO track_facts VALUES (?,?,?,?)",
            [("a", 2019, "Hard Rock", 0), ("b", 0, "", 0), ("c", 1999, "Pop", 1)],
        )
    df = pd.DataFrame(
        {
            "id": ["a", "b", "c"],
            "year": [0, 0, 2001],  # c already has a year: the store must not overwrite it
            "genres": [[], ["rock"], []],
            "known": [False, False, False],
            "explicit": [False, False, False],
            "explicit_known": [False, True, False],  # b was flagged by its dataset already
        }
    )
    stats: dict = {}
    out = apply_track_facts(df, db, stats)
    assert list(out["year"]) == [2019, 0, 2001]
    assert out.loc[0, "genres"] == ["Hard Rock"]
    assert out.loc[1, "genres"] == ["rock"]  # untouched, it already had one
    assert list(out["known"]) == [True, False, True]
    assert list(out["explicit"]) == [False, False, True] and list(out["explicit_known"]) == [True, True, True]
    assert stats["facts_year_filled"] == 1 and stats["facts_genre_filled"] == 2 and stats["facts_explicit_filled"] == 2


def test_track_facts_are_optional(tmp_path):
    import pandas as pd
    from build_catalog import apply_track_facts

    df = pd.DataFrame(
        {"id": ["a"], "year": [0], "genres": [[]], "known": [False], "explicit": [False], "explicit_known": [False]}
    )
    assert apply_track_facts(df, tmp_path / "nope.sqlite3", {}).equals(df)
