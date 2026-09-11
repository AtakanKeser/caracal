"""Pairing a model's answers with the songs that were asked about, and reading a finished batch line."""

from types import SimpleNamespace

from llm_answers import MatchCounts, Usage, cost, match_answers, read_batch_line


def _paired(asked: list[str], *answer_ids: str) -> tuple[dict[str, str], MatchCounts]:
    answers = [SimpleNamespace(id=a) for a in answer_ids]
    pairs, counts = match_answers(asked, answers, lambda a: a.id)
    return {tid: answer.id for tid, answer in pairs}, counts


def test_a_miscopied_id_is_matched_by_position_when_everything_else_is_in_place():
    got, counts = _paired(["a", "b", "c"], "a", "bX", "c")
    assert got == {"a": "a", "b": "bX", "c": "c"}
    assert counts == MatchCounts(by_id=2, by_position=1, unanswered=0, dropped=0)


def test_answers_out_of_order_are_not_trusted_by_position():
    got, counts = _paired(["a", "b", "c"], "a", "c", "bX")
    assert got == {"a": "a", "c": "c"}
    assert counts.unanswered == 1 and counts.dropped == 1 and counts.by_position == 0


def test_an_answer_list_of_another_length_is_not_trusted_by_position():
    got, counts = _paired(["a", "b", "c"], "a", "bX")
    assert got == {"a": "a"}
    assert counts.by_position == 0 and counts.unanswered == 2 and counts.dropped == 1


def test_a_second_answer_for_the_same_song_is_dropped_not_moved():
    got, counts = _paired(["a", "b", "c"], "a", "a", "c")
    assert got == {"a": "a", "c": "c"}
    assert counts.unanswered == 1 and counts.dropped == 1


def test_an_id_given_twice_is_kept_only_from_its_own_slot():
    answers = [SimpleNamespace(id="b", text="for a"), SimpleNamespace(id="b", text="for b")]
    pairs, counts = match_answers(["a", "b"], answers, lambda x: x.id)
    assert [(tid, answer.text) for tid, answer in pairs] == [("b", "for b")]  # never the answer written in a's slot
    assert counts == MatchCounts(by_id=1, by_position=0, unanswered=1, dropped=1)

    got, counts = _paired(["a", "b", "c"], "b", "b")  # a short list: neither copy can be placed
    assert got == {} and counts.unanswered == 3 and counts.dropped == 2


def test_an_unasked_id_is_not_used_for_a_song_answered_elsewhere_by_id():
    got, counts = _paired(["a", "b", "c"], "b", "X", "c")
    assert got == {"b": "b", "c": "c"}  # X sits in b's slot, but b was answered at another position
    assert counts == MatchCounts(by_id=2, by_position=0, unanswered=1, dropped=1)


def _line(body: dict | None, status: int = 200, error=None) -> dict:
    return {"custom_id": "r0", "response": None if body is None else {"status_code": status, "body": body}, "error": error}


def test_a_failed_request_reads_as_nothing():
    for line in (_line(None, error={"message": "rate limited"}), _line({"output": []}, status=500)):
        out = read_batch_line(line)
        assert out.text == "" and out.usage == Usage() and out.effort is None and out.temperature is None


def test_a_batch_line_gives_its_text_usage_and_request_shape():
    body = {
        "output": [{"content": [{"type": "output_text", "text": '{"songs": []}'}, {"type": "refusal", "text": "no"}]}],
        "usage": {
            "input_tokens": 60,
            "output_tokens": 70,
            "input_tokens_details": {"cached_tokens": 10},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
        "reasoning": {"effort": "none"},
        "temperature": 0.0,
    }
    out = read_batch_line(_line(body))
    assert out.text == '{"songs": []}'
    assert out.usage == Usage(60, 70, 10, 0)
    assert (out.effort, out.temperature) == ("none", 0.0)

    bare = read_batch_line(_line({"output": [{"content": [{"type": "output_text", "text": "x"}]}]}))
    assert bare.text == "x" and bare.usage == Usage() and bare.effort is None and bare.temperature is None


def test_cost_is_the_listed_price_and_half_of_it_in_a_batch():
    usage = Usage(input=2_000_000, output=1_000_000)
    assert cost("gpt-5.4-mini", usage, batch=False) == 0.75 * 2 + 4.50
    assert cost("gpt-5.4-mini", usage, batch=True) == (0.75 * 2 + 4.50) / 2
    assert cost("some-unlisted-model", usage, batch=False) == 0.0
