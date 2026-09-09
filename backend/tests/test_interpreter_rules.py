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
