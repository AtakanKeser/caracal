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


def test_metadata_cards_never_invent_and_read_the_catalog_s_list_columns():
    """List-valued columns are unit-separated strings in the parquet, not lists; a card that splits
    them wrongly turns "Justin Bieber" into "J, u, s". Unknown values are left out, never guessed."""
    from types import SimpleNamespace

    from build_cards import SEP, metadata_card

    full = SimpleNamespace(
        name="Peaches",
        primary_artist="Justin Bieber",
        artists=SEP.join(["Justin Bieber", "Daniel Caesar", "Giveon"]),
        year=2021,
        genres=SEP.join(["r&b", "pop"]),
        region="",
        explicit=True,
        explicit_known=True,
    )
    card = metadata_card(full)
    assert card == '"Peaches" by Justin Bieber, Daniel Caesar, Giveon, released 2021. Style: r&b, pop. Explicit lyrics.'

    bare = SimpleNamespace(
        name="Ay", primary_artist="Hünkar", artists="", year=0, genres="", region="turkish", explicit=False, explicit_known=False
    )
    assert metadata_card(bare) == '"Ay" by Hünkar. Turkish music.'  # no year, no style, no explicit claim


def test_only_cards_the_model_stood_behind_reach_the_index(tmp_path):
    """A card the model marked "low" was a guess; a guess in the search index is worse than a gap."""
    import json
    import sqlite3

    from build_cards import enrichment

    db = tmp_path / "caracal.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE track_cards (track_id TEXT, model TEXT, themes TEXT, occasions TEXT, moods TEXT, "
            "summary TEXT, confidence TEXT)"
        )
        conn.executemany(
            "INSERT INTO track_cards VALUES (?,?,?,?,?,?,?)",
            [
                ("a", "m", json.dumps(["heartbreak"]), json.dumps(["breakup"]), json.dumps(["sad"]), "A sad song.", "high"),
                ("b", "m", json.dumps([]), json.dumps([]), json.dumps([]), "", "low"),
                ("c", "m", json.dumps(["Istanbul"]), json.dumps([]), json.dumps([]), "", "medium"),
            ],
        )
    out = enrichment(db)
    assert set(out) == {"a", "c"}  # "b" was a guess and is left out
    assert out["a"] == "A song about heartbreak. Good for breakup. It feels sad. A sad song. "
    assert out["c"] == "A song about Istanbul. "
    assert enrichment(tmp_path / "missing.sqlite3") == {}


def test_store_labels_map_localized_storefront_names():
    from build_catalog import store_families_for

    assert store_families_for("Поп") == ["pop"]
    assert store_families_for("Хип-хоп/Рэп") == ["hip hop"]
    assert store_families_for("Рок") == ["rock"]
    assert "indie / alternative" in store_families_for("Инди")
    assert "indie / alternative" in store_families_for("Инди-поп")
    assert "indie / alternative" not in store_families_for("Индийская")  # Indian, not indie
    assert store_families_for("Rock y Alternativo") == ["rock", "indie / alternative"]
    assert store_families_for("Alternativa y rock en español") == ["rock", "indie / alternative", "latin"]
    assert store_families_for("Banda sonora") == ["soundtrack"]  # not Mexican banda
    assert "latin" in store_families_for("Banda")
    assert "soundtrack" in store_families_for("Trilha Sonora")


def test_store_labels_map_what_only_the_stores_call_it():
    from build_catalog import families_for, store_families_for

    assert "latin" in store_families_for("Música tropical")
    assert "latin" in store_families_for("Forró")
    assert "turkish" in store_families_for("Arabesque")
    assert "world" in store_families_for("Tamil")
    assert store_families_for("Baile Funk") == ["funk / disco"]  # the datasets' "funk carioca" is funk / disco only
    # the union of a store label's families with an older mapping rests on this: the datasets' mapping
    # knows "fantezi pop" as pop, and the store mapping adds the scene
    assert families_for(["fantezi pop"]) == ["pop"]
    assert store_families_for("Fantezi Pop") == ["pop", "turkish"]


def test_labels_that_name_an_audience_map_to_nothing():
    from build_catalog import store_families_for

    for label in ("Christian", "Gospel", "Children's Music", "Holiday", "Karaoke", "Worldwide"):
        assert store_families_for(label) == [], label


def test_store_family_bits_count_what_they_could_not_use():
    import pandas as pd
    from build_catalog import FAMILY_PATTERNS, SEP, store_family_bits

    families = list(FAMILY_PATTERNS)
    labels = pd.Series(["Christian", "Comedy", ["Pop", "Rock"], SEP.join(["Hip-Hop/Rap", "Comedy"]), None])
    bits, unmapped, nothing = store_family_bits(labels, families)
    pop, rock, hip_hop = (1 << families.index(f) for f in ("pop", "rock", "hip hop"))
    assert bits.tolist() == [0, 0, pop | rock, hip_hop, 0]
    assert unmapped == {"Christian": 1}
    assert nothing == {"Comedy": 2}
    # families outside the list asked for are ignored, not an error
    only_pop, _, _ = store_family_bits(pd.Series(["Pop", "Rock"]), ["pop"])
    assert only_pop.tolist() == [1, 0]


def test_the_datasets_mapping_gains_only_the_measured_storefront_names():
    assert families_for(["rock en español"]) == ["rock", "latin"]
    assert families_for(["variété française"]) == ["pop", "world"]
    assert families_for(["dangdut"]) == ["world"]
    assert families_for(["bolero"]) == []  # store-only patterns stay out of the datasets' mapping
