"""scripts/wikidata_genres.py: Wikidata's genres mapped onto our families."""

from __future__ import annotations

from wikidata_genres import Artist, Graph, artist_families, artists, genre_graph, label_families, scene, song_families


def test_a_label_names_its_families_and_the_misreadings_are_set_by_hand():
    assert label_families("alternative rock") == {"rock", "indie / alternative"}
    assert label_families("rhythm and blues") == {"r&b / soul"}  # not blues
    assert label_families("folk-pop") == {"folk / acoustic", "pop"}  # "folk-pop" holds "k-pop"
    assert label_families("reggaeton") == {"latin"}  # holds "reggae"
    assert label_families("hardcore hip-hop") == {"hip hop"}  # not hardcore punk
    assert label_families("Arabesque") == {"turkish"}  # Turkish arabesk, not Arab music
    assert label_families("Forró") == {"latin"}  # accents are dropped before the patterns
    assert label_families("Turkish folk music") == {"turkish", "folk / acoustic"}


def test_the_words_that_mean_something_else_in_wikidata_are_narrowed():
    assert label_families("musical theatre") == {"soundtrack"}
    assert label_families("musical technique") == frozenset()  # "musical" alone no longer means soundtrack
    assert label_families("dance music") == {"electronic"}
    assert label_families("Latin dance") == {"latin"}  # "dance" alone no longer means electronic


def _graph():
    g = Graph()
    for qid, label, parents in (
        ("Q1", "dirty south", ["Q2"]),
        ("Q2", "Southern hip-hop", ["Q3"]),
        ("Q3", "hip-hop", []),
        ("Q10", "chanson", ["Q11"]),
        ("Q11", "song", ["Q12"]),
        ("Q12", "lyrico-musical work", []),
    ):
        g.labels[qid] = label
        g.parents[qid] = parents
    return g


def test_a_genre_without_a_family_takes_its_nearest_ancestors_and_stops_at_what_is_no_genre():
    g = _graph()
    assert g.families("Q1") == ({"hip hop"}, 1)
    # chanson's parent is "song", whose own parent would have said soundtrack by the word "musical"
    assert g.families("Q10") == (frozenset(), -1)


class FakeSparql:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    def select(self, query):
        self.queries.append(query)
        return self.rows(query)


def _b(**cols):
    uri = "http://www.wikidata.org/entity/"
    out = {}
    for k, v in cols.items():
        if k == "label":
            text, lang = v
            out[k] = {"value": text, "xml:lang": lang}
        elif k == "mbid":
            out[k] = {"value": v}
        else:
            out[k] = {"value": uri + v}
    return out


def test_labels_fall_back_to_the_language_neutral_one():
    rows = [
        _b(genre="Q3071", label=("punk rock", "mul")),  # no English label of its own
        _b(genre="Q11399", label=("rock music", "en")),
        _b(genre="Q11399", label=("rock", "mul")),
    ]
    g = genre_graph(FakeSparql(lambda q: rows if "Q3071" in q else []), ["Q3071", "Q11399"], max_depth=0)
    assert g.labels == {"Q3071": "punk rock", "Q11399": "rock music"}


def test_an_artist_keeps_the_families_its_genres_name_often_enough_and_its_scene():
    rows = [
        _b(mbid="tarkan", genre="Q1", country="Q43"),
        _b(mbid="tarkan", genre="Q2", country="Q43"),
        _b(mbid="band", genre="Q1"),
        _b(mbid="band", genre="Q2"),
        _b(mbid="band", genre="Q3"),
        _b(mbid="band", genre="Q4"),
        _b(mbid="band", genre="Q5"),
        _b(mbid="no-genre"),
    ]
    known = artists(FakeSparql(lambda q: rows), ["tarkan", "band", "no-genre", "not-in-wikidata"])
    assert set(known) == {"tarkan", "band", "no-genre"} and known["tarkan"].countries == {"Q43"}
    g = Graph(
        labels={"Q1": "pop music", "Q2": "pop rock", "Q3": "rock music", "Q4": "blues rock", "Q5": "soul"},
        parents={q: [] for q in ("Q1", "Q2", "Q3", "Q4", "Q5")},
    )
    # rock is named three times; pop twice, so it stays; blues and soul once each, and go
    assert artist_families(known["band"], g) == {"rock", "pop"}
    assert artist_families(known["band"], g, keep="every") == {"rock", "pop", "blues", "r&b / soul"}
    assert artist_families(known["tarkan"], g) == {"pop", "rock", "turkish"}  # Turkey makes the scene
    assert song_families(["band", "tarkan", "not-in-wikidata"], known, g) == {"rock", "pop", "turkish"}


def test_the_scene_comes_from_the_country_and_world_never_does():
    assert scene({"Q43"}) == {"turkish"}
    assert scene({"Q96"}) == {"latin"} and scene({"Q29"}) == {"latin"}  # Mexico, Spain
    assert scene({"Q183"}) == frozenset()  # Germany: world is a genre, not a passport
    assert artist_families(Artist(countries={"Q30"}), Graph()) == frozenset()


def test_a_songs_release_language_makes_its_scene_too():
    known = {"singer": Artist(genres={"Q1"}, countries={"Q183"})}  # a pop singer from Germany
    g = Graph(labels={"Q1": "pop music"}, parents={"Q1": []})
    assert song_families(["singer"], known, g) == {"pop"}
    assert song_families(["singer"], known, g, language="tur") == {"pop", "turkish"}  # sings in Turkish
    assert song_families(["singer"], known, g, language="por") == {"pop", "latin"}
    assert song_families(["singer"], known, g, language="deu") == {"pop"}
    assert song_families(["singer"], known, g, language="tur", scenes=False) == {"pop"}
