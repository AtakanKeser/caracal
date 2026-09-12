"""The two replay evals: next-item prediction and the session-half skip test.

Both read the real log, so the parts worth testing are the ones that decide what a number means —
where a tie ranks, what counts as "before this moment", where a sitting breaks, and whether the
scripts admit the sample is too thin. The leakage test is the load-bearing one: a replay that lets
the answer into the prefix would report a scorer that does not exist.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest
from eval_next_item import (
    History,
    Step,
    before,
    bootstrap_ci,
    enough_data,
    evenly_spaced,
    midrank,
    replay,
    summarise,
)
from eval_session_half import (
    attach_verdicts,
    halves,
    session_stats,
    sign_test,
    skip_rate,
    split_sessions,
)

from caracal.routers.profiles import VISIT_GAP

T0 = dt.datetime(2026, 9, 8, 20, 0, 0)


def at(minutes: float) -> dt.datetime:
    return T0 + dt.timedelta(minutes=minutes)


# ----------------------------------------------------------------------------- ranking


def test_a_block_of_ties_ranks_at_its_middle():
    """87.3% of the catalog shares popularity 0, so how ties rank decides the whole column."""
    scores = np.array([5.0, 1.0, 1.0, 1.0, 1.0])
    assert midrank(scores, 0) == 1.0  # nothing above it
    assert midrank(scores, 1) == 3.5  # one above, then the middle of a four-way tie
    assert midrank(scores, 4) == 3.5  # every tied row gets the same place, whatever the sort order


def test_evenly_spaced_covers_the_whole_history():
    """One listener owns 5,145 of the 6,799 plays; their first k steps are not their history."""
    got = evenly_spaced(3, 103, 5)
    assert got == sorted(set(got)) and len(got) == 5
    assert got[0] == 3 and got[-1] == 102
    assert evenly_spaced(0, 4, 10) == [0, 1, 2, 3]  # fewer steps than asked for: take them all
    assert evenly_spaced(5, 6, 1) == [5]
    assert evenly_spaced(4, 4, 5) == []


def test_before_excludes_an_event_stamped_at_the_moment_itself():
    events = [(at(0), "a"), (at(5), "b"), (at(10), "c")]
    assert [e[1] for e in before(events, at(10))] == ["a", "b"]
    assert before(events, at(0)) == []


def test_summarise_counts_recall_and_mrr_as_stated():
    steps = [
        Step("p", 0, False, "", 0, full={"m": 1.0}, pool={"m": 1.0}),
        Step("p", 1, False, "", 0, full={"m": 50.0}, pool={"m": 4.0}),
        Step("p", 2, False, "", 0, full={"m": 4000.0}, pool={"m": 900.0}),
        Step("p", 3, False, "", 0, full={"m": 100.0}, pool={"m": 11.0}),
    ]
    got = summarise(steps, "m")
    assert got["recall@10 in pool"] == 0.5  # ranks 1 and 4 are inside the top ten, 11 and 900 are not
    assert got["recall@100"] == 0.75  # rank 100 counts, 4000 does not
    assert got["MRR"] == pytest.approx((1 + 1 / 50 + 1 / 4000 + 1 / 100) / 4)
    assert summarise([], "m") == {}


def test_the_interval_resamples_listeners_not_predictions():
    rng = np.random.default_rng(0)
    groups = np.array(["a"] * 50 + ["b"] * 50)
    lo, hi = bootstrap_ci(np.ones(100), groups, rng)
    assert lo == hi == 1.0  # nothing varies, so neither does the interval

    # one listener says 1 and the other 0: resampling listeners must be able to reach both ends,
    # which resampling single predictions never would
    lo, hi = bootstrap_ci(np.array([1.0] * 50 + [0.0] * 50), groups, rng)
    assert lo == 0.0 and hi == 1.0

    assert np.isnan(bootstrap_ci(np.ones(5), np.array(["a"] * 5), rng)[0])  # one listener: no interval at all


def test_a_thin_log_is_called_thin():
    assert enough_data(2000, 40)[0]
    ok, why = enough_data(2000, 3)
    assert not ok and "too few" in why
    ok, why = enough_data(12, 40)
    assert not ok and "too few" in why


# ----------------------------------------------------------------------------- leakage


def _history(like_at: dt.datetime) -> History:
    """A jazz listener whose last play is an electronic track they like — but only later.

    Nothing before that final play points at electronic music, so the only way the scorer can rank
    it well is if the replay has handed it a verdict from the future.
    """
    jazz = ["t100", "t101", "t102", "t110", "t111"]
    plays = [(at(i * 3), tid) for i, tid in enumerate(jazz)] + [(at(20), "t140")]
    feedback = [(at(i * 3 + 1), tid, "like", None, "preview") for i, tid in enumerate(jazz)]
    feedback.append((like_at, "t140", "like", None, "preview"))
    return History("leak-test", feedback=sorted(feedback, key=lambda r: r[0]), plays=plays)


def test_the_replay_never_sees_the_answer(catalog):
    """The same history twice: once with the verdict arriving after the play it describes (the real
    case) and once with it arriving before (a leak). The leak must rank the answer better; if the two
    come out equal, the cutoff is not holding and every number the script prints is inflated."""
    honest = replay(catalog, _history(at(21)), warmup=3, max_steps=10, pool=30, seed=1)
    leaked = replay(catalog, _history(at(19)), warmup=3, max_steps=10, pool=30, seed=1)
    assert honest and leaked and len(honest) == len(leaked)

    target = catalog.id_to_idx["t140"]
    h = next(s for s in honest if s.row == target)
    lk = next(s for s in leaked if s.row == target)
    # the leak puts the answer in the top ten of the 48-row fixture (7th) and the honest run does not
    # (20th). It is not 1st even when leaked: the fixture's three Daft Punk tracks are near-identical
    # and W_RAND separates them, which is exactly why the assertion is a gap and not a place.
    assert lk.full["score_all"] <= 10 < h.full["score_all"]
    assert not h.repeat and not lk.repeat  # the listener had never played it before


def test_replay_reports_repeats_and_stays_inside_the_warmup(catalog):
    plays = [(at(i), "t100") for i in range(3)] + [(at(3), "t101"), (at(4), "t100")]
    steps = replay(catalog, History("p", plays=plays), warmup=3, max_steps=10, pool=20, seed=0)
    assert [s.repeat for s in steps] == [False, True]  # t101 is new, the second t100 is not
    assert all(s.profile_id == "p" for s in steps)
    assert all(0.0 < s.pool["chance"] <= 20 for s in steps)


def test_replay_has_nothing_to_say_about_a_listener_who_barely_played(catalog):
    assert replay(catalog, History("p", plays=[(at(0), "t100")]), warmup=3) == []


def test_a_song_the_recommender_had_already_queued_is_marked_as_such(catalog):
    """99.7% of the real plays are songs the scorer itself chose to show, so a step that cannot say
    whether it was one of them cannot be told apart from the scorer agreeing with itself."""
    plays = [(at(0), "t100"), (at(1), "t101"), (at(2), "t102"), (at(3), "t110"), (at(4), "t111")]
    hist = History("p", plays=plays, impressions=[(at(2.5), "t110"), (at(9), "t111")])
    steps = replay(catalog, hist, warmup=3, max_steps=10, pool=20, seed=0)
    # t110 was queued before it was played; t111 only got queued long after, so it does not count
    assert [s.shown for s in steps] == [True, False]


def test_the_pool_can_be_drawn_from_a_narrower_field(catalog):
    """The real run draws the pool from the 282,864 rows with a measured popularity, not from the
    whole catalog, because the queue can only ever offer those."""
    jazz = catalog.indices_for(["t100", "t101", "t102"])
    plays = [(at(i), t) for i, t in enumerate(["t100", "t101", "t102", "t110"])]
    steps = replay(catalog, History("p", plays=plays), warmup=3, max_steps=5, pool=1000, candidates=jazz, seed=0)
    # the field holds three songs, so however many draws are asked for, the pool is those plus the
    # answer itself — never a rank beyond four
    assert steps and all(s.pool[c] <= len(jazz) + 1 for s in steps for c in ("chance", "popularity", "score_all"))


# ----------------------------------------------------------------------------- sittings


def test_a_sitting_breaks_on_the_same_gap_the_app_uses():
    gap = VISIT_GAP.total_seconds() / 60
    plays = [(at(0), "a"), (at(gap - 1), "b"), (at(2 * gap), "c"), (at(2 * gap + 1), "d")]
    got = split_sessions(plays)
    assert [[t for _, t in s] for s in got] == [["a", "b"], ["c", "d"]]
    assert split_sessions([]) == []
    # Exactly the gap stays inside the sitting, because that is what the app does: routers/profiles.py
    # opens a new visit only on "now - last > VISIT_GAP", which is False when the silence is exactly
    # VISIT_GAP. The assertion here used to read the comparison the other way round.
    assert len(split_sessions([(at(0), "a"), (at(gap), "b")])) == 1
    assert len(split_sessions([(at(0), "a"), (at(gap + 1), "b")])) == 2


def test_a_verdict_belongs_to_its_own_play():
    plays = [(at(0), "a"), (at(5), "b"), (at(10), "c")]
    feedback = [
        (at(1), "a", "skip", 0.1, "preview"),  # the verdict on a
        (at(6), "z", "skip", None, "preview"),  # another song entirely: never stands in
        (at(40), "b", "complete", None, "preview"),  # half an hour later: a different hearing
        (at(9.5), "c", "like", None, "preview"),  # stamped just before its play row
    ]
    assert attach_verdicts(plays, feedback) == ["skip", None, "like"]


def test_the_nearest_verdict_wins_when_a_song_is_played_twice():
    plays = [(at(0), "a")]
    feedback = [(at(15), "a", "complete", None, "p"), (at(2), "a", "skip", None, "p")]
    assert attach_verdicts(plays, feedback) == ["skip"]


def test_halves_give_the_odd_play_to_the_second_half():
    assert halves(["a", "b", "c", "d"]) == (["a", "b"], ["c", "d"])
    assert halves(["a", "b", "c"]) == (["a"], ["b", "c"])
    assert halves([]) == ([], [])
    assert skip_rate(["skip", "complete", "skip", "like"]) == 0.5
    assert skip_rate([]) == 0.0


def test_the_sign_test_is_exact_and_two_sided():
    assert sign_test(11, 11) == 1.0
    assert sign_test(0, 0) == 1.0  # every sitting flat: nothing to test
    assert sign_test(0, 5) == pytest.approx(2 / 32)
    assert sign_test(5, 0) == sign_test(0, 5)


def test_a_sitting_is_only_halved_once_it_has_enough_judged_plays():
    """Unjudged plays are left out of both halves rather than counted as listened-through."""
    plays = [(at(i), f"t{i}") for i in range(8)]
    feedback = [(at(i + 0.2), f"t{i}", "skip" if i < 3 else "complete", None, "preview") for i in range(6)]
    hist = History("p", feedback=feedback, plays=plays)

    assert session_stats([hist], min_judged=7) == []  # only 6 of the 8 plays were judged
    (stat,) = session_stats([hist], min_judged=6)
    assert stat.judged == 6 and stat.profile_id == "p"
    assert stat.first == 1.0 and stat.second == 0.0 and stat.delta == -1.0
