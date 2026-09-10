import pytest

from caracal.interpreter.rules import RulesInterpreter

FAMILIES = ["pop", "rock", "hip hop", "jazz", "turkish", "electronic", "r&b / soul", "folk / acoustic"]


@pytest.fixture(scope="module")
def rules():
    return RulesInterpreter(FAMILIES)


@pytest.mark.parametrize(
    "text,action",
    [
        ("skip", "skip"),
        ("next please", "skip"),
        ("pause", "pause"),
        ("turn it up", "volume_up"),
        ("sesi kıs", "volume_down"),
        ("devam", "resume"),
    ],
)
def test_quick_controls(rules, text, action):
    intent = rules.quick_control(text)
    assert intent and intent.kind == "control" and intent.action == action


def test_long_sentences_skip_the_fast_path(rules):
    assert rules.quick_control("play something that makes me want to skip work") is None


def test_mood_genre_and_decade(rules):
    intent = rules.interpret("play me some sad 90s hip hop")
    feats = {f.feature: f for f in intent.filters}
    assert intent.kind == "recommend"
    assert feats["valence"].op == "<"
    assert feats["genre"].value == "hip hop"
    assert feats["year"].value == [1990.0, 1999.0]


def test_hip_hop_beats_pop_substring(rules):
    intent = rules.interpret("hip hop")
    assert [f.value for f in intent.filters if f.feature == "genre"] == ["hip hop"]


def test_alias_and_turkish(rules):
    intent = rules.interpret("bana enerjik türkçe bir şeyler aç")
    feats = {f.feature: f for f in intent.filters}
    assert feats["genre"].value in ("türkçe", "turkish")
    assert feats["energy"].op == ">"


def test_specific_song_request(rules):
    intent = rules.interpret("play bohemian rhapsody by queen")
    assert intent.kind == "play" and intent.query == "bohemian rhapsody queen"


def test_explicit_negation_and_alias_normalisation(rules):
    intent = rules.interpret("workout music from the 2000s, nothing explicit")
    feats = {f.feature: f for f in intent.filters}
    assert feats["explicit"].value is False and feats["year"].value == [2000.0, 2009.0]
    assert [f.value for f in rules.interpret("some rap").filters if f.feature == "genre"] == ["hip hop"]


def test_control_words_inside_a_song_request_are_not_controls(rules):
    intent = rules.interpret("put on the next episode by dr dre")
    assert intent.kind == "play" and intent.query == "next episode dr dre"
    assert rules.interpret("skip this one please").kind == "control"
    assert rules.interpret("please pause the music").action == "pause"


def test_reset_and_chat(rules):
    assert rules.interpret("surprise me").kind == "reset"
    assert rules.interpret("hello there").kind == "chat"


def test_era_variants(rules):
    assert rules._find_era("some 1980s stuff") == (1980, 1989)
    assert rules._find_era("the 2000s") == (2000, 2009)
    assert rules._find_era("eighties") == (1980, 1989)
    # a bare year is that year: "2026" asks for this year's music, not the whole decade
    assert rules._find_era("from 1994") == (1994, 1994)
    assert rules._find_era("2026 pop") == (2026, 2026)
    assert rules._find_era("nothing here") is None


def test_keywords_match_whole_words_only(rules):
    # "sadece" (Turkish for "only") contains "sad"; it must not turn a request into a sad-songs filter
    assert not [f for f in rules.interpret("sadece tarkan sarkilari").filters if f.feature == "valence"]
    assert [f for f in rules.interpret("sad songs").filters if f.feature == "valence"]


def test_every_genre_word_is_seen(rules):
    assert rules._find_genres(rules.normalise("sad turkish jazz")) == ["turkish", "jazz"]
    assert rules._find_genres(rules.normalise("just pop")) == ["pop"]


def test_turkish_decades_and_controls(rules):
    assert rules._find_era("90'lar rock") == (1990, 1999)
    assert rules._find_era("seksenler") == (1980, 1989)
    assert rules._find_era("2000'ler pop") == (2000, 2009)
    for text, action in [("sustur", "mute"), ("sesi geri aç", "unmute"), ("bunu beğendim", "like"), ("bunu sevmedim", "dislike")]:
        assert rules.interpret(text).action == action, text


def test_words_no_rule_can_read_are_left_over(rules):
    assert rules.unexplained("sad 90s rock") == []
    assert rules.unexplained("hüzünlü şarkılar çal") == []
    assert rules.unexplained("before 1980 rock") == ["before"]
    assert rules.unexplained("bu yılın popüler şarkıları") == ["bu", "yılın"]
    assert rules.unexplained("Sezen Aksu Gülümse akustik") == ["sezen", "aksu", "gülümse"]


def test_the_model_is_told_the_current_year():
    from caracal.interpreter.prompt import system_prompt

    assert "The current year is 2026" in system_prompt(["pop"], year=2026)


def test_turkish_words_for_how_a_song_should_sound(rules):
    def features(text: str) -> set[str]:
        return {f.feature for f in rules.interpret(text).filters}

    assert features("uyku için müzik") >= {"energy", "acousticness"}
    assert features("yoga") >= {"energy", "instrumentalness"}
    assert features("meditasyon") >= {"instrumentalness", "energy"}
    assert features("sabah koşusu") >= {"energy", "tempo"}
    assert features("spor salonu için") >= {"energy", "tempo"}
    # "koşul" is a different word, and a request the rules cannot read is left to the model
    assert features("koşullar neler") == set()
    # an occasion says nothing about how a song sounds; guessing one here would be inventing
    assert features("düğün için şarkılar") == set()


def test_a_message_that_leans_on_the_conversation_says_so():
    from caracal.interpreter.rules import references_earlier

    for follow_up in [
        "aynısı ama daha hareketli",
        "bunun gibi şeyler",
        "biraz daha sakin",
        "bir önceki isteğime dön",
        "the same but faster",
        "more of these",
        "dün akşamki gibi",
    ]:
        assert references_earlier(follow_up), follow_up
    for standalone in ["sad 90s rock", "türkçe rap", "düğün için şarkılar", "koşu için dakikada 170 vuruş"]:
        assert not references_earlier(standalone), standalone


def test_a_condition_the_catalog_cannot_check_is_named_not_dropped():
    """ "4 dakikadan uzun olmasın" came back as `duration <= 240` and simply did not happen. Names
    the catalog knows otherwise are translated; the rest are admitted to."""
    from caracal.interpreter import _sanitise
    from caracal.interpreter.schema import Filter, Intent

    intent = _sanitise(
        Intent(
            kind="recommend",
            filters=[
                Filter(feature="duration", op="<", value=240),
                Filter(feature="bpm", op=">", value=120),
                Filter(feature="mood_colour", op="=", value="blue"),
                Filter(feature="genre", op="=", value="rock"),
            ],
        )
    )
    applied = {(f.feature, f.value) for f in intent.filters}
    assert ("duration_ms", 240_000.0) in applied  # seconds, as the model meant them
    assert ("tempo", 120.0) in applied
    assert ("genre", "rock") in applied
    assert intent.unsupported == ["mood_colour"]


def test_a_language_is_not_a_performer(catalog):
    """ "türkçe rap" keeps coming back as artist = turkish, which finds bands with turkish in their
    name. When the catalog has a family by that name, that is plainly what was meant."""
    from caracal.interpreter import _sanitise
    from caracal.interpreter.schema import Filter, Intent

    intent = _sanitise(
        Intent(
            kind="recommend",
            filters=[Filter(feature="artist", op="=", value="turkish"), Filter(feature="artist", op="=", value="Tarkan")],
        )
    )
    assert [(f.feature, f.value) for f in intent.filters] == [("genre", "turkish"), ("artist", "Tarkan")]


def test_an_exclusion_the_catalog_cannot_check_is_named_not_applied(catalog):
    """An exclusion is a condition too. "no sad ones" over a feature the catalog does not have was
    negating a rule that matched everything, which emptied the catalog and then blamed the request."""
    from caracal.interpreter import _sanitise
    from caracal.interpreter.schema import Filter, Intent

    intent = _sanitise(
        Intent(
            kind="recommend",
            filters=[Filter(feature="genre", op="=", value="rock")],
            exclude=[Filter(feature="mood_colour", op="=", value="sad")],
        )
    )
    assert [f.feature for f in intent.exclude] == []
    assert intent.unsupported == ["mood_colour"]

    # and even if one slips through, the catalog refuses to read "matched nothing" as "exclude all"
    everything = catalog.filter_mask([{"feature": "mood_colour", "op": "=", "value": "sad", "exclude": True}])
    assert everything.all()


def test_turkish_genre_words_are_the_genres_they_name():
    from caracal.catalog import FAMILY_ALIASES, fold

    for word, family in [
        ("caz", "jazz"),
        ("klasik", "classical"),
        ("elektronik", "electronic"),
        ("türkü", "folk / acoustic"),
        ("film müziği", "soundtrack"),
    ]:
        assert FAMILY_ALIASES[fold(word)] == family, word
