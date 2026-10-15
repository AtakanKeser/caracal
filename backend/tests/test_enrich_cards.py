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


def _output(cards: list[dict], status: int = 200, error=None, custom_id: str = "r0") -> dict:
    body = {
        "output": [{"content": [{"type": "output_text", "text": json.dumps({"cards": cards})}]}],
        "usage": {"input_tokens": 60, "output_tokens": 70},
    }
    return {"custom_id": custom_id, "response": {"status_code": status, "body": body}, "error": error}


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


def _card(tid: str, theme: str) -> dict:
    return {
        "id": tid,
        "language": "Turkish",
        "themes": [theme],
        "occasions": [],
        "moods": [],
        "summary": "",
        "confidence": "high",
    }


def test_collect_keeps_a_card_whose_id_the_model_miscopied(tmp_path, monkeypatch, capsys):
    """A 22-character id copied back wrong used to throw the card away; the request's own order still says whose it is."""
    import enrich_cards as mod

    state = tmp_path / "enrich_batches.json"
    entry = {"id": "b1", "model": "gpt-5.4-nano", "prompt_version": 1, "songs": ["t1", "t2"], "batch_size": 16, "file": "a.jsonl"}
    state.write_text(json.dumps([entry]))
    monkeypatch.setattr(mod, "BATCH_STATE", state)
    line = json.dumps(_output([_card("t1", "the sea"), _card("t2X", "the city")]))

    class Batch:
        status, output_file_id, error_file_id, request_counts = "completed", "f1", None, None

    class Client:
        batches = type("B", (), {"retrieve": staticmethod(lambda i: Batch())})
        files = type("F", (), {"content": staticmethod(lambda i: type("R", (), {"text": line})())})

    written: list[tuple] = []

    class Session:
        def merge(self, row):
            written.append((row.track_id, row.themes))

        def commit(self):
            pass

    assert mod.collect(Client(), Session()) == 0
    assert written == [("t1", ["the sea"]), ("t2", ["the city"])]
    assert "recovered by position: 1" in capsys.readouterr().out


def _collect(mod, monkeypatch, tmp_path, entry: dict, output: str | None) -> list[tuple]:
    """Run collect over one completed batch whose output file reads `output` (None: no output file at all)."""
    state = tmp_path / "enrich_batches.json"
    state.write_text(json.dumps([entry]))
    monkeypatch.setattr(mod, "BATCH_STATE", state)

    class Batch:
        status, output_file_id, error_file_id, request_counts = "completed", None if output is None else "f1", "e1", None

    def content(file_id):
        if not file_id:  # as the SDK does
            raise ValueError("Expected a non-empty value for `file_id`")
        return type("R", (), {"text": "failed\n" if file_id == "e1" else output})()

    class Client:
        batches = type("B", (), {"retrieve": staticmethod(lambda i: Batch())})
        files = type("F", (), {"content": staticmethod(content)})

    written: list[tuple] = []

    class Session:
        def merge(self, row):
            written.append((row.track_id, row.themes))

        def commit(self):
            pass

    assert mod.collect(Client(), Session()) == 0
    assert json.loads(state.read_text()) == []
    return written


def test_collect_reads_each_request_s_songs_from_its_own_slice(tmp_path, monkeypatch):
    """Output lines come back in any order, and a batch is read with the request size it was sent with."""
    import enrich_cards as mod

    songs = [f"s{k}" for k in range(6)]
    entry = {"id": "b1", "model": "gpt-5.4-nano", "prompt_version": 1, "songs": songs, "batch_size": 2, "file": "a.jsonl"}
    answers = {"r2": ["s4", "s5X"], "r0": ["s0", "s1"], "r1": ["s2", "s3"]}  # the last request first, one id miscopied
    output = "\n".join(
        json.dumps(_output([_card(tid, f"about {tid.rstrip('X')}") for tid in ids], custom_id=r)) for r, ids in answers.items()
    )
    written = _collect(mod, monkeypatch, tmp_path, entry, output)
    assert sorted(written) == [(s, [f"about {s}"]) for s in songs]


def test_collect_passes_over_a_batch_in_which_every_request_failed(tmp_path, monkeypatch):
    import enrich_cards as mod

    entry = {"id": "b1", "model": "gpt-5.4-nano", "prompt_version": 1, "songs": ["t1"], "batch_size": 16, "file": "a.jsonl"}
    assert _collect(mod, monkeypatch, tmp_path, entry, None) == []


def test_the_live_path_keeps_a_card_whose_id_the_model_miscopied(tmp_path, monkeypatch, capsys):
    import sys

    import enrich_cards as mod

    from caracal import db as db_mod
    from caracal.config import get_settings

    pd.DataFrame(
        [
            {
                "id": "t1",
                "name": "Ay",
                "primary_artist": "Hünkar",
                "year": 0,
                "genres": "",
                "popularity": 50,
                "pop_known": True,
                "has_features": True,
            },
            {
                "id": "t2",
                "name": "Yol",
                "primary_artist": "Hünkar",
                "year": 0,
                "genres": "",
                "popularity": 40,
                "pop_known": True,
                "has_features": True,
            },
        ]
    ).to_parquet(tmp_path / "catalog.parquet", index=False)
    monkeypatch.setattr(mod, "DATA", tmp_path)
    monkeypatch.setattr(get_settings(), "database_url", get_settings().database_url)  # put back after the test
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'cards.sqlite3'}")
    monkeypatch.setattr(mod, "OpenAI", lambda **kwargs: object())

    def ask(client, model, rows):
        assert list(rows["id"]) == ["t1", "t2"]
        return [Card(**_card("t1", "the sea")), Card(**_card("t2X", "the road"))], (100, 50)

    monkeypatch.setattr(mod, "ask", ask)
    monkeypatch.setattr(sys, "argv", ["enrich_cards.py", "--model", "gpt-5.4-nano", "--limit", "2", "--workers", "1"])
    assert mod.main() == 0

    from caracal.db import TrackCard

    session = next(db_mod.get_session())
    assert {(c.track_id, tuple(c.themes)) for c in session.query(TrackCard)} == {("t1", ("the sea",)), ("t2", ("the road",))}
    assert "recovered by position: 1" in capsys.readouterr().out


def test_the_rebuilt_catalog_is_carded_history_first_then_in_its_planned_order():
    """The history is on the old ids, which the remap carries over; the rest follow plan_cards.py's
    order, not popularity (ranked within a language there) or audio features (none have them)."""
    import enrich_cards as mod

    df = pd.DataFrame({"id": ["mb-a", "mb-b", "mb-c", "mb-d"], "popularity": [100, 90, 100, 10], "has_features": False})

    class Result(list):
        pass

    class Session:
        def __init__(self):
            self.calls = 0

        def execute(self, stmt):
            self.calls += 1
            # plays, likes, recommendations: in that order
            return Result({1: [("old-d",)], 2: [("old-x",)], 3: [("old-b",)]}[self.calls])

    remap = {"old-d": "mb-d", "old-b": "mb-b"}
    out = mod.priority_ids(Session(), df, remap, order=["mb-c", "mb-a", "mb-b", "mb-d"])
    assert out == ["mb-d", "mb-b", "mb-c", "mb-a"]


def test_a_reasoning_model_is_asked_to_think_as_little_as_it_was_told(rows, monkeypatch):
    import enrich_cards as mod

    assert "reasoning" not in request_line("r0", "gpt-5.4-nano", rows)["body"]
    monkeypatch.setattr(mod, "REASONING", {"effort": "minimal"})
    assert request_line("r0", "gpt-5-nano", rows)["body"]["reasoning"] == {"effort": "minimal"}


def test_collect_keeps_each_finished_batch_s_output_on_disk(tmp_path, monkeypatch):
    import enrich_cards as mod

    state = tmp_path / "enrich_batches.json"
    state.write_text(json.dumps([{"id": "b1", "model": "gpt-5-nano", "prompt_version": 1, "songs": ["t1"], "file": "a"}]))
    monkeypatch.setattr(mod, "BATCH_STATE", state)
    line = json.dumps(_output([_card("t1", "the sea")]))

    class Batch:
        status, output_file_id, error_file_id, request_counts = "completed", "f1", None, None

    class Client:
        batches = type("B", (), {"retrieve": staticmethod(lambda i: Batch())})
        files = type("F", (), {"content": staticmethod(lambda i: type("R", (), {"text": line})())})

    class Session:
        def merge(self, row):
            pass

        def commit(self):
            pass

    assert mod.collect(Client(), Session()) == 0
    assert (tmp_path / "raw" / "enrich_out_b1.jsonl").read_text() == line
