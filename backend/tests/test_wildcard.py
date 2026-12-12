"""The wildcard: one slot the scorer did not choose, drawn at random and logged with its chance."""

from __future__ import annotations

import eval_wildcard as ev
import numpy as np
import pytest

from caracal import db as db_mod
from caracal.db import Feedback, Profile, Recommendation
from caracal.recommender import EXPLORE_AFTER, WILDCARD_REASON, TasteProfile, build_queue


def _warm(catalog, signals: int = 6, families=None) -> TasteProfile:
    return TasteProfile(
        positive=catalog.vector_from_tracks(catalog.indices_for(["t000", "t001", "t002"])),
        signal_count=signals,
        family_weights=families if families is not None else {"rock": 1.0},
    )


def _wildcards(q) -> list:
    return [r for r in q.items if r.explore_kind == "wildcard"]


def test_the_wildcard_is_off_unless_the_caller_asks(catalog):
    warm = _warm(catalog)
    default = build_queue(catalog, warm, [], size=6, seed=0)
    off = build_queue(catalog, warm, [], size=6, seed=0, wildcard_rate=0.0)
    assert [(r.track.id, r.score) for r in default.items] == [(r.track.id, r.score) for r in off.items]
    assert not _wildcards(default)


def test_a_known_listener_gets_one_slot_the_scorer_did_not_choose(catalog):
    warm = _warm(catalog)
    for seed in range(25):
        chosen = build_queue(catalog, warm, [], size=6, seed=seed, wildcard_rate=0.0)
        q = build_queue(catalog, warm, [], size=6, seed=seed, wildcard_rate=1.0)
        (wild,) = _wildcards(q)
        assert q.items[-1] is wild and wild.explore and wild.reason == WILDCARD_REASON
        # the draw comes after scoring, so the scorer's own picks are exactly what they were
        assert [r.track.id for r in q.items[:-1]] == [r.track.id for r in chosen.items[:-1]]
        assert wild.track.id not in {r.track.id for r in q.items[:-1]}
        n = 1 / wild.propensity
        assert 0 < wild.propensity <= 1 and abs(n - round(n)) < 1e-9  # one chance in however many there were
        assert all(r.score_rank is not None and r.score_rank >= 0 for r in q.items)
        assert all(r.propensity is None for r in q.items[:-1])  # chosen songs have no chance to report


def test_the_draw_is_spread_and_its_chance_is_the_one_it_logs(catalog):
    warm = _warm(catalog)
    drawn = [_wildcards(build_queue(catalog, warm, [], size=6, seed=s, wildcard_rate=1.0))[0] for s in range(300)]
    counts: dict[str, int] = {}
    for w in drawn:
        counts[w.track.id] = counts.get(w.track.id, 0) + 1
    mean_chance = float(np.mean([w.propensity for w in drawn]))
    assert len(counts) >= 0.5 / mean_chance  # most of what could be drawn was drawn
    # nothing takes far more than its chance: a uniform draw puts each song near mean_chance of the time
    assert max(counts.values()) / len(drawn) < 4 * mean_chance


def test_no_wildcard_in_an_answer_or_before_the_listener_is_known(catalog):
    warm = _warm(catalog)
    rock = {"feature": "genre", "op": "=", "value": "rock"}
    for seed in range(10):
        assert not _wildcards(build_queue(catalog, warm, [rock], size=6, seed=seed, wildcard_rate=1.0))
        named = catalog.indices_for(["t140"])
        assert not _wildcards(build_queue(catalog, warm, [], size=6, seed=seed, seed_rows=named, wildcard_rate=1.0))
        assert not _wildcards(build_queue(catalog, TasteProfile(), [], size=6, seed=seed, wildcard_rate=1.0))
        early = _warm(catalog, signals=EXPLORE_AFTER - 1)
        assert not _wildcards(build_queue(catalog, early, [], size=6, seed=seed, wildcard_rate=1.0))


def test_a_queue_takes_one_detour_at_most(catalog):
    warm = _warm(catalog)  # rock at 1.0, so the scorer's own detour is available too
    for seed in range(20):
        on = build_queue(catalog, warm, [], size=6, seed=seed, wildcard_rate=1.0)
        assert [r.explore_kind for r in on.items if r.explore] == ["wildcard"]
        off = build_queue(catalog, warm, [], size=6, seed=seed, wildcard_rate=0.0)
        assert [r.explore_kind for r in off.items if r.explore] in ([], ["discovery"])


def _known_profile(app_client) -> str:
    pid = app_client.post("/profiles", json={"name": "Wild"}).json()["id"]
    body = {"families": ["rock"], "decades": [], "moods": [], "seed_track_ids": []}
    assert app_client.put(f"/profiles/{pid}/onboarding", json=body).status_code == 200
    for tid in ("t000", "t001", "t030", "t031", "t130", "t140"):
        assert app_client.post(f"/profiles/{pid}/feedback", json={"track_id": tid, "kind": "like"}).status_code == 201
    return pid


def test_the_impression_keeps_the_kind_the_rank_and_the_chance(app_client, monkeypatch):
    from caracal.config import get_settings

    monkeypatch.setattr(get_settings(), "wildcard_rate", 1.0)
    pid = _known_profile(app_client)
    q = app_client.post(f"/profiles/{pid}/queue", json={"size": 4}).json()
    kinds = [it.get("explore_kind") for it in q["items"]]
    assert kinds.count("wildcard") == 1
    wild = next(it for it in q["items"] if it.get("explore_kind") == "wildcard")

    with db_mod._SessionLocal() as s:
        rows = s.query(Recommendation).filter(Recommendation.queue_id == q["queue_id"]).order_by(Recommendation.position).all()
        by_id = {r.id: r for r in rows}
        row = by_id[wild["recommendation_id"]]
        assert row.explore and row.explore_kind == "wildcard" and 0 < row.propensity <= 1 and row.score_rank >= 0
        assert all(r.score_rank is not None for r in rows)
        assert all(r.propensity is None for r in rows if r.id != row.id)

    # the verdict lands on that slot, which is what the evaluation reads
    body = {"track_id": wild["track"]["id"], "kind": "skip", "progress": 0.1, "recommendation_id": wild["recommendation_id"]}
    assert app_client.post(f"/profiles/{pid}/feedback", json=body).status_code == 201
    with db_mod._SessionLocal() as s:
        fb = s.query(Feedback).filter(Feedback.recommendation_id == wild["recommendation_id"]).one()
        assert fb.kind == "skip"


def test_a_set_put_aside_never_carries_a_wildcard(app_client, monkeypatch):
    """Nobody sees a set built for later until it is played, and a draw nobody saw measures nothing."""
    from caracal.config import get_settings

    monkeypatch.setattr(get_settings(), "wildcard_rate", 1.0)
    pid = _known_profile(app_client)
    for _ in range(8):
        later = app_client.post(f"/profiles/{pid}/queue", json={"size": 4, "for_later": True}).json()
        assert all(it.get("explore_kind") != "wildcard" for it in later["items"])


# ----------------------------------------------------------------------------- the evaluation


def test_verdicts_take_the_clearer_word():
    assert ev.verdict(["complete", "dislike"]) == 0
    assert ev.verdict(["skip", "like"]) == 1
    assert ev.verdict(["skip", "complete"]) == 1
    assert ev.verdict(["complete", "skip"]) == 0
    assert ev.verdict(["preview_complete"]) is None


@pytest.fixture()
def wild_db(tmp_path):
    path = tmp_path / "wild.sqlite3"
    db_mod.reset_engine_for_tests(f"sqlite:///{path}")
    return path


def _log(path, rows: list[tuple[str, str, int, str | None]]) -> None:
    """(profile, track, score rank, feedback kind or None) per wildcard shown."""
    with db_mod._SessionLocal() as s:
        for pid in {r[0] for r in rows}:
            s.add(Profile(id=pid, name=pid))
        s.flush()
        for n, (pid, tid, rank, kind) in enumerate(rows):
            rec = Recommendation(
                profile_id=pid,
                queue_id=f"q{n}",
                position=0,
                track_id=tid,
                source="queue",
                explore=True,
                explore_kind="wildcard",
                score_rank=rank,
                propensity=0.01,
            )
            s.add(rec)
            s.flush()
            if kind:
                s.add(Feedback(profile_id=pid, track_id=tid, kind=kind, recommendation_id=rec.id))
        s.commit()
    db_mod._engine.dispose()


def test_a_scorer_that_ranks_every_kept_song_higher_scores_one(wild_db):
    rows = []
    for p in ("a", "b", "c"):
        rows += [(p, f"k{p}{i}", 10 + i, "like") for i in range(8)]  # kept, ranked near the top
        rows += [(p, f"s{p}{i}", 200 + i, "skip") for i in range(8)]  # skipped, ranked far down
        rows += [(p, f"u{p}", 50, None)]  # shown, never reached: no verdict
    _log(wild_db, rows)
    got, shown, listeners = ev.load(wild_db)
    assert (len(got), shown, listeners) == (48, 51, 3)
    s = ev.summarize(got)
    assert s["readable"] and s["scorer"]["auc"] == 1.0 and s["scorer"]["ci"] == (1.0, 1.0)


def test_a_scorer_that_knows_nothing_scores_a_half(wild_db):
    rows = []
    for p in ("a", "b", "c"):
        for i in range(10):
            rows += [(p, f"k{p}{i}", 100 + i, "like"), (p, f"s{p}{i}", 100 + i, "skip")]  # same ranks
    _log(wild_db, rows)
    got, _, _ = ev.load(wild_db)
    assert ev.summarize(got)["scorer"]["auc"] == 0.5


def test_too_few_verdicts_are_reported_as_counts_not_a_rate(wild_db, capsys):
    _log(wild_db, [("a", "k1", 10, "like"), ("a", "s1", 90, "skip")])
    assert ev.main(["--db", str(wild_db)]) == 0
    out = capsys.readouterr().out
    assert "too few to read" in out and "AUC" not in out


def test_a_database_from_before_the_wildcard_is_read_as_empty(tmp_path, capsys):
    import sqlite3

    old = tmp_path / "old.sqlite3"
    con = sqlite3.connect(old)
    con.executescript(
        "CREATE TABLE recommendations (id INTEGER PRIMARY KEY, profile_id TEXT, track_id TEXT);"
        "CREATE TABLE feedback (id INTEGER PRIMARY KEY, track_id TEXT, kind TEXT);"
    )
    con.close()
    assert ev.load(old) == ([], 0, 0)
    assert ev.main(["--db", str(old)]) == 0
    assert "nothing to read yet" in capsys.readouterr().out
