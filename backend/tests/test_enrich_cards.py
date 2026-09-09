"""The card enricher's two paths: what it sends, and what it makes of what comes back."""

import json

import pandas as pd
import pytest
from enrich_cards import Card, Cards, answer_of, listing_for, request_line, text_format
from pydantic import ValidationError


@pytest.fixture()
def rows() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"id": "t1", "name": "Şımarık", "primary_artist": "Tarkan", "year": 1997, "genres": "turkish pop\x1fdance pop"},
            {"id": "t2", "name": "Ay", "primary_artist": "Hünkar", "year": 0, "genres": ""},
        ]
    )


def test_the_songs_are_listed_with_only_what_is_known(rows):
    assert listing_for(rows).splitlines() == [
        "id=t1 | Şımarık — Tarkan (1997) genres=turkish pop, dance pop",
        "id=t2 | Ay — Hünkar",  # no year, no genres: nothing invented to fill the line
    ]


def test_a_batch_line_asks_the_same_question_as_a_live_call(rows):
    line = request_line("r0", "gpt-5.4-nano", rows)
    assert line["method"] == "POST" and line["url"] == "/v1/responses" and line["custom_id"] == "r0"
    body = line["body"]
    assert body["model"] == "gpt-5.4-nano"
    assert [m["role"] for m in body["input"]] == ["system", "user"]
    assert body["input"][1]["content"] == listing_for(rows)
    fmt = body["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True
    assert fmt["schema"]["properties"]["cards"]  # the shape the answer must take
    assert json.dumps(line)  # a line the provider can read is a line json can write


def _output(cards: list[dict], status: int = 200, error=None) -> dict:
    body = {
        "output": [{"content": [{"type": "output_text", "text": json.dumps({"cards": cards})}]}],
        "usage": {"input_tokens": 60, "output_tokens": 70},
    }
    return {"custom_id": "r0", "response": {"status_code": status, "body": body}, "error": error}


def test_a_finished_batch_line_becomes_cards():
    card = {
        "id": "t1",
        "language": "Turkish",
        "themes": ["flirtation"],
        "occasions": ["wedding"],
        "moods": ["playful"],
        "summary": "A playful Turkish pop hit.",
        "confidence": "high",
    }
    cards, (tin, tout) = answer_of(_output([card]))
    assert [c.id for c in cards] == ["t1"] and cards[0].occasions == ["wedding"]
    assert (tin, tout) == (60, 70)


def test_a_request_that_failed_costs_nothing_and_yields_nothing():
    assert answer_of(_output([], status=500)) == ([], (0, 0))
    assert answer_of({"custom_id": "r0", "error": {"message": "rate limited"}, "response": None}) == ([], (0, 0))


def test_an_answer_that_is_not_a_card_is_dropped_not_guessed_at():
    line = _output([])
    line["response"]["body"]["output"][0]["content"][0]["text"] = "sorry, I cannot help"
    cards, tokens = answer_of(line)
    assert cards == [] and tokens == (60, 70)  # the tokens were still spent, the answer is not usable


def test_the_schema_the_provider_is_given_matches_the_model_the_answer_is_read_with():
    fmt = text_format()
    assert fmt["name"] == "Cards"
    assert set(fmt["schema"]["$defs"]["Card"]["required"]) == set(Card.model_fields)
    with pytest.raises(ValidationError):
        Cards.model_validate_json('{"cards": [{"id": 5}]}')


def test_collect_writes_the_cards_and_leaves_unfinished_batches_alone(tmp_path, monkeypatch):
    """Two batches, one finished and one not: the finished one's cards are written and it is dropped
    from the state file; the other is kept so a later run picks it up."""
    import enrich_cards as mod

    state = tmp_path / "enrich_batches.json"
    state.write_text(
        json.dumps(
            [
                {"id": "b_done", "model": "gpt-5.4-nano", "prompt_version": 1, "songs": ["t1"], "file": "a.jsonl"},
                {"id": "b_running", "model": "gpt-5.4-nano", "prompt_version": 1, "songs": ["t2"], "file": "b.jsonl"},
            ]
        )
    )
    monkeypatch.setattr(mod, "BATCH_STATE", state)

    card = {
        "id": "t1",
        "language": "Turkish",
        "themes": ["the city"],
        "occasions": [],
        "moods": [],
        "summary": "",
        "confidence": "high",
    }
    line = json.dumps(_output([card]))

    class Batch:
        def __init__(self, status):
            self.status, self.output_file_id, self.error_file_id, self.request_counts = status, "f1", None, None

    class Client:
        batches = type("B", (), {"retrieve": staticmethod(lambda i: Batch("completed" if i == "b_done" else "in_progress"))})
        files = type("F", (), {"content": staticmethod(lambda i: type("R", (), {"text": line})())})

    written: list[tuple] = []

    class Session:
        def merge(self, row):
            written.append((row.track_id, row.model, row.themes))

        def commit(self):
            pass

    assert mod.collect(Client(), Session()) == 0
    assert written == [("t1", "gpt-5.4-nano", ["the city"])]
    assert [e["id"] for e in json.loads(state.read_text())] == ["b_running"]
