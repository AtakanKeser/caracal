"""The chat command path: the rule fast-path, then the model, then a permanent memo of its answer."""

import pytest

from caracal import deps
from caracal.interpreter.schema import Intent


class FakeLLM:
    name = "fake-llm"
    model = "fake-1"
    system = "a system prompt"

    def __init__(self) -> None:
        self.calls = 0
        self.contexts: list[str] = []

    def interpret(self, text: str, context: str = "") -> Intent:
        self.calls += 1
        self.contexts.append(context)
        return Intent(
            kind="recommend",
            filters=[{"feature": "genre", "op": "=", "value": "jazz"}],
            reply="from the llm",
        )


@pytest.fixture()
def llm(app_client):
    """A stand-in model on the shared interpreter, restored afterwards."""
    fake = FakeLLM()
    interpreter = deps.get_interpreter()
    interpreter.llm = fake
    try:
        yield fake
    finally:
        interpreter.llm = None


def _profile(app_client, name: str) -> str:
    return app_client.post("/profiles", json={"name": name}).json()["id"]


def _command(app_client, pid: str, message: str) -> dict:
    r = app_client.post(f"/profiles/{pid}/command", json={"message": message})
    assert r.status_code == 200, r.text
    return r.json()["intent"]


def test_repeating_a_message_is_answered_from_the_cache(app_client, llm):
    pid = _profile(app_client, "Cache")
    message = "put on something jazzy for a rainy evening"

    first = _command(app_client, pid, message)
    assert first["provider"] == "fake-llm" and llm.calls == 1

    second = _command(app_client, pid, message)
    assert second["provider"] == "cache"
    assert llm.calls == 1  # the model was not asked twice
    assert second["filters"] == first["filters"] and second["reply"] == first["reply"]
    # a cache hit costs nothing, so it must not eat into the daily budget
    assert second["llm_remaining_today"] == first["llm_remaining_today"]


def test_the_cache_is_shared_between_listeners(app_client, llm):
    message = "give me something loud for the gym please"
    _command(app_client, _profile(app_client, "First"), message)
    assert llm.calls == 1
    second = _command(app_client, _profile(app_client, "Second"), message)
    assert second["provider"] == "cache" and llm.calls == 1


def test_case_accents_and_punctuation_share_one_entry(app_client, llm):
    pid = _profile(app_client, "Fold")
    _command(app_client, pid, "bana biraz hüzünlü akşam müziği aç lütfen şimdi")
    assert llm.calls == 1
    again = _command(app_client, pid, "BANA BIRAZ HUZUNLU AKSAM MUZIGI AC LUTFEN SIMDI!!")
    assert again["provider"] == "cache" and llm.calls == 1


def test_short_unambiguous_requests_skip_the_model(app_client, llm):
    pid = _profile(app_client, "Fast")
    intent = _command(app_client, pid, "sad 90s rock")
    assert llm.calls == 0
    assert intent["provider"] == "rules (fast path)" and intent["kind"] == "recommend"
    features = {f["feature"] for f in intent["filters"]}
    assert {"genre", "year"} <= features
    assert intent["llm_remaining_today"] == 40  # nothing was charged


def test_negation_is_left_to_the_model(app_client, llm):
    intent = _command(app_client, _profile(app_client, "Negation"), "rock but not metal")
    assert llm.calls == 1 and intent["provider"] == "fake-llm"


def test_a_new_prompt_version_invalidates_old_entries(app_client, llm):
    pid = _profile(app_client, "Version")
    message = "play me something warm and slow tonight"
    _command(app_client, pid, message)
    assert llm.calls == 1
    llm.system = "a different system prompt"  # e.g. the prompt was edited or the model swapped
    again = _command(app_client, pid, message)
    assert again["provider"] == "fake-llm" and llm.calls == 2


def test_the_fast_path_declines_what_it_cannot_fully_understand(app_client, llm):
    """A keyword hiding inside another word, or two genre words, is the model's job, not a first match."""
    pid = _profile(app_client, "Careful")
    intent = _command(app_client, pid, "sadece Tarkan şarkıları")  # "sad" inside "sadece"
    assert intent["provider"] == "fake-llm" and llm.calls == 1
    intent = _command(app_client, pid, "sad turkish jazz")  # two genres: which one, or both?
    assert intent["provider"] == "fake-llm" and llm.calls == 2


def test_words_the_rules_cannot_read_go_to_the_model(app_client, llm):
    pid = _profile(app_client, "Leftover")
    intent = _command(app_client, pid, "bu yılın popüler şarkıları")  # "popüler" is a keyword, "bu yılın" is not
    assert intent["provider"] == "fake-llm" and llm.calls == 1


def test_a_control_beats_a_stale_cached_answer(app_client, llm):
    """The cache holds model answers; a control or a fully understood request is answered before it."""
    from caracal import intent_cache
    from caracal.db import get_session

    interpreter = deps.get_interpreter()
    session = next(get_session())
    intent_cache.store(session, intent_cache.key_for("sustur", interpreter.cache_version), Intent(kind="chat", reply="?"))
    intent = _command(app_client, _profile(app_client, "Stale"), "sustur")
    assert intent["kind"] == "control" and intent["action"] == "mute" and intent["provider"] != "cache"
    assert llm.calls == 0


def test_the_conversation_reaches_the_model_only_when_it_is_referred_to(app_client, llm):
    """A follow-up needs to know what it follows; a request that stands on its own must not become a
    different question for every listener, or the answer to it could never be shared."""
    pid = _profile(app_client, "Following")
    _command(app_client, pid, "put on something jazzy for a rainy evening")
    assert llm.contexts == [""]  # stands on its own

    _command(app_client, pid, "aynısı ama daha hareketli")
    assert llm.calls == 2 and "Current request" in llm.contexts[-1]

    # the same standalone message is still one shared answer, not one per conversation
    second = _command(app_client, _profile(app_client, "Other"), "put on something jazzy for a rainy evening")
    assert second["provider"] == "cache" and llm.calls == 2


def test_the_conversation_reaches_back_past_the_current_request(app_client, llm):
    """ "bir önceki isteğime dön" needs the request before the current one, so a few are kept."""
    pid = _profile(app_client, "Back")
    for message in ["pop", "jazz", "rock"]:  # the rules answer these, so the labels are the real ones
        _command(app_client, pid, message)
    _command(app_client, pid, "bir önceki isteğime dön")
    context = llm.contexts[-1]
    assert "Earlier requests, oldest first:" in context
    assert "pop" in context and "jazz" in context and "Current request: rock" in context

    _command(app_client, pid, "reset")
    _command(app_client, pid, "aynısı olsun")
    assert "Earlier requests" not in llm.contexts[-1]  # a reset clears the conversation too


def test_the_admission_survives_the_cache(app_client, llm):
    """ "I have no way to filter by X" is part of what was understood. It was being left out of the
    stored intent, so the second listener to ask the same thing was told nothing."""
    from caracal.interpreter.schema import Filter

    llm.interpret = lambda text, context="": Intent(
        kind="recommend", filters=[Filter(feature="mood_colour", op="=", value="blue")], reply="Rock."
    )
    pid = _profile(app_client, "Admission")
    first = _command(app_client, pid, "songs in a blue mood colour")
    assert "no way to filter by mood_colour" in first["reply"]

    second = _command(app_client, _profile(app_client, "Second"), "songs in a blue mood colour")
    assert second["provider"] == "cache"
    assert "no way to filter by mood_colour" in second["reply"]
