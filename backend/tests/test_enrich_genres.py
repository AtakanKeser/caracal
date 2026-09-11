"""The genre pass: what it sends, which songs it picks, and what it makes of what comes back.

Nothing here reaches a provider: every client is a fake, and every database is a temporary file.
"""

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import enrich_genres as eg
import pandas as pd
import pytest
from build_catalog import FAMILY_PATTERNS, SEP
from conftest import NEXT, V2, gap_rows
from sqlalchemy import insert, inspect, select
from sqlalchemy.exc import IntegrityError

from caracal import db as db_mod
from caracal import genre_policy as gp
from caracal.config import get_settings
from caracal.db import GenreLabel
from caracal.genre_policy import PromptGate

GATED_SHA = "b097b0239e497374cbb49a2f6ca98c605570dfcb08481b832b735aafe8748ef7"


def _refuse(*args, **kwargs):
    raise AssertionError("nothing may be constructed or opened here")


def test_the_prompt_is_the_one_the_gate_measured():
    text = eg.prompt_text(2)
    assert len(text) == 1392
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == GATED_SHA == gp.LLM_GATES[V2].prompt_sha256
    with pytest.raises(FileNotFoundError):
        eg.prompt_text(9)


def test_a_prompt_its_gate_did_not_measure_is_never_sent(gap_catalog_dir, tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(gp.LLM_GATES, V2, replace(gp.LLM_GATES[V2], prompt_sha256="0" * 64))
    monkeypatch.setattr(eg, "OpenAI", _refuse)
    monkeypatch.setattr(eg, "open_writer", _refuse)
    assert eg.main(["--data", str(gap_catalog_dir), "--db", str(tmp_path / "labels.sqlite3"), "--limit", "5"]) == 1
    out = capsys.readouterr().out
    assert "not the one its gate measured" in out and GATED_SHA in out


@pytest.fixture()
def rows() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"id": "t1", "name": "Şımarık", "primary_artist": "Tarkan", "year": 1997, "genres": "turkish pop"},
            {"id": "t2", "name": "Ay", "primary_artist": "Hünkar", "year": 0, "genres": ""},
        ]
    )


def test_the_listing_is_the_gated_line_and_never_carries_genres(rows):
    assert eg.listing_for(rows).splitlines() == ["id=t1 | Şımarık — Tarkan (1997)", "id=t2 | Ay — Hünkar"]


def test_a_batch_line_is_the_request_the_gate_measured(rows):
    line = eg.request_line("r0", "gpt-5.4-mini", "SYSTEM", rows)
    assert line["method"] == "POST" and line["url"] == "/v1/responses" and line["custom_id"] == "r0"
    body = line["body"]
    assert set(body) == {"model", "input", "text", "max_output_tokens", "store", "temperature"}
    assert body["max_output_tokens"] == 4000 and body["store"] is False and body["temperature"] == 0
    assert body["input"] == [{"role": "system", "content": "SYSTEM"}, {"role": "user", "content": eg.listing_for(rows)}]
    fmt = body["text"]["format"]
    assert fmt["name"] == "Guesses" and fmt["strict"] is True
    guess = fmt["schema"]["$defs"]["Guess"]
    assert guess["properties"]["families"]["items"]["enum"] == list(FAMILY_PATTERNS)
    assert guess["properties"]["confidence"]["enum"] == ["high", "medium", "low"]
    assert guess["required"] == ["id", "families", "confidence"]
    assert json.dumps(line)


def _write(d: Path, frame: pd.DataFrame) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(d / "catalog.parquet", index=False)
    return d


def test_the_gap_is_the_same_whichever_shape_the_parquet_has(tmp_path, gap_db):
    rows = gap_rows()
    for r in rows:
        if r["id"] == "t122":
            r["popularity"] = 70  # the copied store label is what this row is here to show, not its popularity
    fixture = _write(tmp_path / "fixture", pd.DataFrame([{k: v for k, v in r.items() if k != "has_features"} for r in rows]))
    real = pd.DataFrame(rows)
    real["genres"] = real["genres"].map(SEP.join)
    real["artists"] = real["artists"].map(SEP.join)
    real["pop_known"] = real["popularity"] > 0
    labels = eg.store_labels(gap_db)

    expected = {"t030", "t031", "t070", "t071", "t072", "t130", "t131", "t132", "t140", "t141", "t142", "t122"}
    from_fixture = eg.gap_ids(eg.read_catalog(fixture), labels, 40)
    from_real = eg.gap_ids(eg.read_catalog(_write(tmp_path / "real", real)), labels, 40)
    assert from_fixture == from_real and set(from_real) == expected  # t032 is below 40, t000 has the datasets' genres
    popularity = real.set_index("id").loc[from_real, "popularity"].tolist()
    assert popularity == sorted(popularity, reverse=True)

    real.loc[real["id"] == "t031", "pop_known"] = False
    real.loc[real["id"] == "t160", "genres"] = ""  # a chart song stays out even with nothing in its genres
    assert set(eg.gap_ids(eg.read_catalog(_write(tmp_path / "real2", real)), labels, 40)) == expected - {"t031"}


def test_songs_in_a_batch_not_yet_collected_are_not_sent_again(gap_catalog_dir, gap_db, monkeypatch, capsys):
    state = _state(gap_catalog_dir, ("b1", {"r0": ["t070", "t071"]}))
    assert eg.in_pending_batches(state, V2, GATED_SHA) == {"t070", "t071"}
    assert eg.in_pending_batches(state, V2, "0" * 64) == set()  # sent with another prompt: this one has not asked yet
    assert eg.in_pending_batches(state, NEXT, GATED_SHA) == set()

    df = eg.read_catalog(gap_catalog_dir)
    todo, notes = eg.select(df, gap_db, V2, waiting={"t070", "t071"})
    assert set(todo) == {"t072", "t122"} and notes["in a batch not yet collected"] == 2
    assert {"t070", "t071"} <= set(eg.select(df, gap_db, V2, waiting={"t070", "t071"}, redo=True)[0])

    monkeypatch.setattr(eg, "OpenAI", _refuse)
    monkeypatch.setattr(eg, "open_writer", _refuse)
    assert eg.main(["--dry-run", "--data", str(gap_catalog_dir), "--db", str(gap_db)]) == 0
    assert "in a batch not yet collected 2" in capsys.readouterr().out


def test_an_ids_file_keeps_its_order_and_skips_what_was_answered(tmp_path, gap_catalog_dir, gap_db):
    path = tmp_path / "ids.txt"
    path.write_text("# a pilot\nt141\nt070  # Adele, nobody has answered\nt030\nt141\nnot-a-song\n\nt000\n")
    df = eg.read_catalog(gap_catalog_dir)
    assert eg.ids_from_file(path, set(df["id"])) == (["t141", "t070", "t030", "t000"], 1, 1)

    todo, notes = eg.select(df, gap_db, V2, ids_path=path)
    assert todo == ["t070"] and notes["already answered"] == 3
    assert eg.select(df, gap_db, V2, ids_path=path, redo=True)[0] == ["t141", "t070", "t030", "t000"]
    assert eg.select(df, gap_db, NEXT, ids_path=path)[0] == ["t141", "t070", "t000"]


def _guess(tid: str, families: list[str], confidence: str = "high") -> eg.Guess:
    return eg.Guess(id=tid, families=families, confidence=confidence)


def _labels(session) -> set[tuple]:
    columns = (GenreLabel.track_id, GenreLabel.family, GenreLabel.source, GenreLabel.version, GenreLabel.confidence)
    return set(session.execute(select(*columns)).all())


def test_store_writes_one_row_per_family_and_replaces_its_own_earlier_answer(tmp_path):
    session = eg.open_writer(tmp_path / "labels.sqlite3")
    tally = eg.store(session, V2, [("t1", _guess("t1", ["pop", "rock", "latin", "world"])), ("t2", _guess("t2", [], "low"))])
    session.commit()
    assert _labels(session) == {
        ("t1", "pop", "llm", V2, "high"),
        ("t1", "rock", "llm", V2, "high"),
        ("t1", "latin", "llm", V2, "high"),  # at most three, in the model's order
        ("t2", "", "llm", V2, "low"),  # asked, nothing usable: remembered so it is not bought again
    }
    assert tally["high"] == 1 and tally["low"] == 1

    eg.store(session, V2, [("t1", _guess("t1", ["electronic"], "medium"))])
    eg.store(session, NEXT, [("t1", _guess("t1", ["pop"]))])  # another version sits beside it
    session.commit()
    assert {row for row in _labels(session) if row[0] == "t1"} == {
        ("t1", "electronic", "llm", V2, "medium"),
        ("t1", "pop", "llm", NEXT, "high"),
    }

    with pytest.raises(IntegrityError):
        session.execute(insert(GenreLabel), [{"track_id": "t1", "family": "electronic", "source": "llm", "version": V2}])
    session.rollback()


def _batch_line(
    custom_id: str, songs: list[dict], effort: str | None = "none", temperature: float | None = 0.0, usage: dict | None = None
) -> str:
    """One finished batch line; an effort or temperature of None leaves it out of the body, as a response might."""
    body: dict = {
        "output": [{"content": [{"type": "output_text", "text": json.dumps({"songs": songs})}]}],
        "usage": usage or {"input_tokens": 100, "output_tokens": 40},
    }
    if effort is not None:
        body["reasoning"] = {"effort": effort}
    if temperature is not None:
        body["temperature"] = temperature
    return json.dumps({"custom_id": custom_id, "response": {"status_code": 200, "body": body}, "error": None})


class FakeClient:
    """The Batch API: every batch reads `output`, except those in `failed`, which have only an error file."""

    def __init__(self, statuses: dict[str, str], output: str, failed: frozenset[str] = frozenset(), errors: str = ""):
        def retrieve(batch_id):
            ok = batch_id not in failed
            return SimpleNamespace(
                status=statuses[batch_id],
                output_file_id="out" if ok else None,
                error_file_id=None if ok else "err",
                request_counts=None,
            )

        def content(file_id):
            if not file_id:  # as the SDK does
                raise ValueError("Expected a non-empty value for `file_id`")
            return SimpleNamespace(text=errors if file_id == "err" else output)

        self.batches = SimpleNamespace(retrieve=retrieve)
        self.files = SimpleNamespace(content=content)


def _state(d: Path, *entries: tuple[str, dict[str, list[str]]], sha: str = GATED_SHA) -> Path:
    state = d / "genre_batches.json"
    state.write_text(
        json.dumps(
            [
                {
                    "id": batch_id,
                    "model": "gpt-5.4-mini",
                    "prompt_version": 2,
                    "version": V2,
                    "prompt_sha256": sha,
                    "file": "genres.jsonl",
                    "requests": requests,
                }
                for batch_id, requests in entries
            ]
        )
    )
    return state


@pytest.mark.parametrize(
    ("effort", "temperature", "version"),
    [
        ("low", 0.0, f"{V2}+shape-low-t0"),
        ("none", 1.0, f"{V2}+shape-none-t1"),
        (None, None, f"{V2}+shape-unknown-tunknown"),  # a response that does not say is not the gated one either
    ],
)
def test_an_answer_in_another_shape_is_kept_under_a_version_no_policy_trusts(tmp_path, capsys, effort, temperature, version):
    state = _state(tmp_path, ("b1", {"r0": ["t1"]}))
    line = _batch_line("r0", [{"id": "t1", "families": ["pop"], "confidence": "high"}], effort=effort, temperature=temperature)
    session = eg.open_writer(tmp_path / "labels.sqlite3")
    assert eg.collect(FakeClient({"b1": "completed"}, line), session, state, eg.current_prompts()) == 0
    assert set(session.execute(select(GenreLabel.version)).scalars()) == {version}
    assert gp.tier_for("llm", version, "high", "pop", None) == gp.UNUSED
    assert "1 request answered in another shape" in capsys.readouterr().out


def test_answers_to_a_prompt_its_gate_did_not_measure_are_kept_under_a_version_no_policy_trusts(tmp_path, capsys):
    """Sent with a prompt that was tuned afterwards, the gate now naming the tuned one: the old answers must
    not become trusted, and a changed prompt file is said even when the answers do count."""
    line = _batch_line("r0", [{"id": "t1", "families": ["pop"], "confidence": "high"}])
    session = eg.open_writer(tmp_path / "labels.sqlite3")
    state = _state(tmp_path, ("b1", {"r0": ["t1"]}), sha="1" * 64)
    assert eg.collect(FakeClient({"b1": "completed"}, line), session, state, eg.current_prompts()) == 0
    assert set(session.execute(select(GenreLabel.version)).scalars()) == {f"{V2}+sha-11111111"}
    assert gp.tier_for("llm", f"{V2}+sha-11111111", "high", "pop", None) == gp.UNUSED
    out = capsys.readouterr().out
    assert "no gate for gpt-5.4-mini/genre-v2 measured the prompt" in out and "0 requests answered in another shape" in out

    other = eg.open_writer(tmp_path / "second.sqlite3")
    state = _state(tmp_path, ("b2", {"r0": ["t1"]}))  # sent with the gated prompt; the file changed since
    assert eg.collect(FakeClient({"b2": "completed"}, line), other, state, {2: "0" * 64}) == 0
    assert (
        "the prompt file changed after this batch was sent; its answers go under gpt-5.4-mini/genre-v2" in capsys.readouterr().out
    )
    assert set(other.execute(select(GenreLabel.version)).scalars()) == {V2}


def test_a_finished_batch_with_no_output_file_leaves_its_songs_for_a_later_run(tmp_path, capsys):
    """When every request of a batch fails the provider writes only an error file; collecting must go on."""
    state = _state(tmp_path, ("b_failed", {"r0": ["t1", "t2"], "r1": ["t3"]}), ("b_done", {"r0": ["t4"]}))
    line = _batch_line("r0", [{"id": "t4", "families": ["rock"], "confidence": "high"}])
    client = FakeClient({"b_failed": "completed", "b_done": "completed"}, line, failed=frozenset({"b_failed"}), errors="e0\ne1\n")
    session = eg.open_writer(tmp_path / "labels.sqlite3")
    assert eg.collect(client, session, state, {}) == 0
    assert _labels(session) == {("t4", "rock", "llm", V2, "high")}
    assert json.loads(state.read_text()) == []
    out = capsys.readouterr().out
    assert "b_failed: completed, 0 songs answered, 2 requests failed" in out and "unanswered, left for a later run: 3" in out


def test_collect_keeps_an_answer_whose_id_the_model_miscopied(tmp_path, capsys):
    asked = ["5ExcrymqrHd9SAuZOMVnLK", "t2"]
    songs = [
        {"id": "5ExcrymqrHd9SAuZOMvNLK", "families": ["pop"], "confidence": "high"},  # miscopied, first slot
        {"id": "t2", "families": ["rock"], "confidence": "medium"},
    ]
    session = eg.open_writer(tmp_path / "labels.sqlite3")
    assert (
        eg.collect(
            FakeClient({"b1": "completed"}, _batch_line("r0", songs)), session, _state(tmp_path, ("b1", {"r0": asked})), {}
        )
        == 0
    )
    assert _labels(session) == {("5ExcrymqrHd9SAuZOMVnLK", "pop", "llm", V2, "high"), ("t2", "rock", "llm", V2, "medium")}
    assert "recovered by position: 1" in capsys.readouterr().out


def test_collect_commits_a_chunk_of_requests_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(eg, "COMMIT_EVERY", 2)
    requests = {f"r{k}": [f"t{k}"] for k in range(5)}
    output = "\n".join(_batch_line(f"r{k}", [{"id": f"t{k}", "families": ["pop"], "confidence": "high"}]) for k in range(5))
    session = eg.open_writer(tmp_path / "labels.sqlite3")
    commits: list[int] = []
    commit = session.commit
    monkeypatch.setattr(session, "commit", lambda: (commits.append(1), commit()))
    eg.collect(FakeClient({"b1": "completed"}, output), session, _state(tmp_path, ("b1", requests)), {})
    assert len(commits) == 3
    assert set(session.execute(select(GenreLabel.track_id)).scalars()) == {f"t{k}" for k in range(5)}


def test_collect_writes_finished_batches_and_leaves_running_ones_alone(tmp_path, capsys):
    state = _state(tmp_path, ("b_done", {"r0": ["t1"]}), ("b_running", {"r0": ["t2"]}))
    line = _batch_line(
        "r0",
        [{"id": "t1", "families": ["electronic"], "confidence": "high"}],
        usage={"input_tokens": 2_000_000, "output_tokens": 0},
    )
    session = eg.open_writer(tmp_path / "labels.sqlite3")
    assert eg.collect(FakeClient({"b_done": "completed", "b_running": "in_progress"}, line), session, state, {}) == 0
    assert _labels(session) == {("t1", "electronic", "llm", V2, "high")}
    assert [entry["id"] for entry in json.loads(state.read_text())] == ["b_running"]
    out = capsys.readouterr().out
    assert "tokens: 2,000,000 in" in out and "$0.75 at the batch rate" in out  # $1.50 listed, half in a batch


class LiveClient:
    """The provider for the live path: answers each request with `answer(ids)` and keeps what it was sent.
    `before(k)` runs as request k arrives, before it is answered."""

    def __init__(self, answer, before=None):
        self.answer, self.before = answer, before
        self.sent: list[dict] = []
        self.responses = SimpleNamespace(parse=self.parse)

    def parse(self, **kwargs):
        if self.before is not None:
            self.before(len(self.sent))
        self.sent.append(kwargs)
        ids = [line.split(" | ")[0].removeprefix("id=") for line in kwargs["input"][1]["content"].splitlines()]
        songs, effort = self.answer(ids)
        return SimpleNamespace(
            output_parsed=eg.Guesses(songs=songs),
            usage={"input_tokens": 50, "output_tokens": 20},
            reasoning=SimpleNamespace(effort=effort),
            temperature=0.0,
        )


LIVE_SONGS = ["t030", "t031", "t070", "t071", "t140", "t141"]


def _run_live(client, session, gap_catalog_dir) -> int:
    by_id = eg.read_catalog(gap_catalog_dir).set_index("id")
    return eg.run_live(client, session, "gpt-5.4-mini", 2, eg.prompt_text(2), by_id, LIVE_SONGS, workers=1, remaining=0)


def test_the_live_path_sends_the_gated_request_and_files_each_answer_where_it_belongs(
    tmp_path, gap_catalog_dir, monkeypatch, capsys
):
    monkeypatch.setattr(eg, "BATCH", 2)

    def answer(ids):
        if ids == ["t030", "t031"]:
            return [_guess("t030", ["rock"]), _guess("t031X", ["rock"])], "none"  # the second id miscopied
        return [_guess(t, ["pop"]) for t in ids], "low" if ids == ["t070", "t071"] else "none"

    client = LiveClient(answer)
    session = eg.open_writer(tmp_path / "labels.sqlite3")
    assert _run_live(client, session, gap_catalog_dir) == 0
    assert len(client.sent) == 3
    for kwargs in client.sent:
        assert kwargs["model"] == "gpt-5.4-mini" and kwargs["text_format"] is eg.Guesses
        assert kwargs["temperature"] == 0 and kwargs["max_output_tokens"] == 4000 and kwargs["store"] is False
        assert kwargs["input"][0] == {"role": "system", "content": eg.prompt_text(2)}
    low = f"{V2}+shape-low-t0"
    assert dict(session.execute(select(GenreLabel.track_id, GenreLabel.version)).all()) == {
        "t030": V2,
        "t031": V2,
        "t070": low,
        "t071": low,
        "t140": V2,
        "t141": V2,
    }
    out = capsys.readouterr().out
    assert "recovered by position: 1" in out and "1 request answered in another shape" in out


def test_the_live_path_stops_after_three_answers_in_another_shape(tmp_path, gap_catalog_dir, monkeypatch, capsys):
    monkeypatch.setattr(eg, "BATCH", 1)
    client = LiveClient(lambda ids: ([_guess(t, ["pop"]) for t in ids], "low"))
    session = eg.open_writer(tmp_path / "labels.sqlite3")
    assert _run_live(client, session, gap_catalog_dir) == 0
    versions = set(session.execute(select(GenreLabel.track_id, GenreLabel.version)).all())
    assert len(versions) == 3 and {v for _, v in versions} == {f"{V2}+shape-low-t0"}  # paid for, kept, never trusted
    assert "nothing more is sent" in capsys.readouterr().out


def test_the_live_path_holds_no_write_lock_while_a_request_is_out(tmp_path, gap_catalog_dir, monkeypatch):
    """The backend and the listening pass write to the same database and give up on a lock after 5 s; a
    transaction left open across provider round trips made their writes fail."""
    monkeypatch.setattr(eg, "BATCH", 2)
    db = tmp_path / "labels.sqlite3"
    handled = [threading.Event() for _ in LIVE_SONGS]
    match = eg.match_answers

    def matched(*args):
        out = match(*args)
        next(e for e in handled if not e.is_set()).set()
        return out

    blocked: list[str] = []

    def before(k: int) -> None:
        if not k:
            return
        handled[k - 1].wait(5)
        time.sleep(0.05)  # time enough for the answer before this one to be written, if it were written now
        try:
            with closing(sqlite3.connect(db, timeout=0.01)) as other:
                other.execute("CREATE TABLE IF NOT EXISTS probe (k INTEGER)")
                other.execute("INSERT INTO probe VALUES (?)", (k,))
                other.commit()
        except sqlite3.OperationalError as exc:
            blocked.append(str(exc))

    monkeypatch.setattr(eg, "match_answers", matched)
    session = eg.open_writer(db)
    assert _run_live(LiveClient(lambda ids: ([_guess(t, ["pop"]) for t in ids], "none"), before), session, gap_catalog_dir) == 0
    assert blocked == []
    assert set(session.execute(select(GenreLabel.track_id)).scalars()) == set(LIVE_SONGS)


def test_answers_to_a_version_no_gate_names_stay_untrusted_when_a_gate_arrives(tmp_path, gap_catalog_dir, monkeypatch, capsys):
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    (prompts / "genre-v9.txt").write_text("a prompt still being tuned", encoding="utf-8")
    monkeypatch.setattr(eg, "PROMPTS", prompts)
    client = LiveClient(lambda ids: ([_guess(t, ["turkish"]) for t in ids], "none"))
    monkeypatch.setattr(eg, "OpenAI", lambda **kwargs: client)
    ids = tmp_path / "ids.txt"
    ids.write_text("t130\nt131\n")
    db = tmp_path / "labels.sqlite3"
    args = ["--prompt-version", "9", "--ids", str(ids), "--data", str(gap_catalog_dir), "--db", str(db)]

    assert eg.main(args) == 0
    stored = f"{NEXT}+sha-{eg.sha256_of('a prompt still being tuned')[:8]}"
    assert "trusted by no policy" in capsys.readouterr().out
    with closing(sqlite3.connect(db)) as conn:
        assert {v for (v,) in conn.execute("SELECT version FROM genre_labels")} == {stored}
    tuned = PromptGate(prompt_sha256="3" * 64, strong={"high": frozenset({"turkish"})}, scene_check="test")
    monkeypatch.setitem(gp.LLM_GATES, NEXT, tuned)  # the gate the tuned prompt earned
    assert gp.tier_for("llm", stored, "high", "turkish", None) == gp.UNUSED
    monkeypatch.delitem(gp.LLM_GATES, NEXT)

    assert eg.main(args) == 0 and len(client.sent) == 1  # asked once: the same prompt does not pay twice


@pytest.mark.parametrize("db_exists", [False, True])
def test_a_dry_run_sends_nothing_and_writes_nothing_but_the_batch_file(tmp_path, gap_catalog_dir, gap_db, monkeypatch, db_exists):
    monkeypatch.setattr(eg, "OpenAI", _refuse)
    monkeypatch.setattr(eg, "open_writer", _refuse)
    monkeypatch.setattr(db_mod, "get_engine", _refuse)
    db = gap_db if db_exists else tmp_path / "never.sqlite3"
    before = db.read_bytes() if db_exists else b""
    out_dir = tmp_path / "batches"
    assert eg.main(["--batch", "--dry-run", "--data", str(gap_catalog_dir), "--db", str(db), "--out-dir", str(out_dir)]) == 0
    files = list(out_dir.glob("*.jsonl"))
    assert len(files) == 1 and json.loads(files[0].read_text().splitlines()[0])["body"]["temperature"] == 0
    assert db.exists() is db_exists and (not db_exists or db.read_bytes() == before)
    assert not (gap_catalog_dir / "genre_batches.json").exists()


def test_an_existing_database_gets_the_genre_labels_table(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite3"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE profiles (id VARCHAR(32) PRIMARY KEY, name VARCHAR(80))")
        conn.commit()
    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", settings.database_url)  # put back after the test
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    db_mod.reset_engine_for_tests(f"sqlite:///{path}")
    assert "genre_labels" in inspect(db_mod.get_engine()).get_table_names()
