"""The accounting that ties a recommendation to what became of it.

Two links were missing, and without them no claim about learning can be checked. Feedback did not
say which impression it answered, so an outcome had to be guessed from (profile, track, day): of the
7,670 feedback rows in the live database only 939 (12.2%) match exactly one impression in that
window, 4,978 (64.9%) match two or more and 1,753 (22.9%) match none. A play said only that
something started, never how much was heard — and 7,414 of those 7,670 rows (96.7%) came from a
30-second preview, where "complete" means half a minute rather than a song.
"""

from __future__ import annotations

import pytest
from sqlalchemy import delete, select


def _profile(client, name="Ada") -> str:
    r = client.post("/profiles", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _feedback_rows(profile_id: str):
    from caracal.db import Feedback, get_session

    session = next(get_session())
    session.expire_all()
    rows = select(Feedback).where(Feedback.profile_id == profile_id).order_by(Feedback.id)
    return session.execute(rows).scalars().all()


def test_a_queue_hands_out_the_impression_ids_it_logged(app_client):
    """Every slot comes back with the id of the row it was logged as, in the order it was logged.

    The ids are what the client sends back later; without them the link cannot be made at all.
    """
    from caracal.db import Recommendation, get_session

    pid = _profile(app_client)
    q = app_client.post(f"/profiles/{pid}/queue", json={"size": 4}).json()
    ids = [it["recommendation_id"] for it in q["items"]]
    assert all(isinstance(i, int) for i in ids) and len(set(ids)) == len(ids)

    session = next(get_session())
    logged = (
        session.execute(select(Recommendation).where(Recommendation.queue_id == q["queue_id"]).order_by(Recommendation.position))
        .scalars()
        .all()
    )
    assert [r.id for r in logged] == ids
    assert [r.track_id for r in logged] == [it["track"]["id"] for it in q["items"]]

    # a queue answered by the chat carries them too, or every request made in words is unaccounted for
    played = app_client.post(f"/profiles/{pid}/command", json={"message": "play tarkan anthem"}).json()["queue"]
    assert all(isinstance(it["recommendation_id"], int) for it in played["items"])


def test_a_set_built_for_later_is_shown_to_nobody_and_so_has_no_impression(app_client):
    """Being queued is not being seen: a set built to be put aside is logged as nothing, and its
    items must not pretend to point at an impression that was never written."""
    pid = _profile(app_client)
    q = app_client.post(f"/profiles/{pid}/queue", json={"size": 3, "for_later": True}).json()
    assert q["queue_id"] is None
    assert all(it["recommendation_id"] is None for it in q["items"])


def test_feedback_records_which_impression_it_answers(app_client):
    pid = _profile(app_client)
    q = app_client.post(f"/profiles/{pid}/queue", json={"size": 3}).json()
    liked, skipped = q["items"][0], q["items"][1]

    r = app_client.post(
        f"/profiles/{pid}/feedback",
        json={"track_id": liked["track"]["id"], "kind": "like", "recommendation_id": liked["recommendation_id"]},
    )
    assert r.status_code == 201
    # a client written before the field keeps working, and says nothing rather than guessing
    r = app_client.post(f"/profiles/{pid}/feedback", json={"track_id": skipped["track"]["id"], "kind": "skip"})
    assert r.status_code == 201

    rows = _feedback_rows(pid)
    assert [(f.kind, f.recommendation_id) for f in rows] == [
        ("like", liked["recommendation_id"]),
        ("skip", None),
    ]


def test_an_impression_that_is_not_this_listeners_costs_the_signal_nothing(app_client):
    """The column is a real foreign key, so a dangling id fails the insert outright — which would
    cost the listener the like they just gave. A page left open across "forget my taste" holds
    exactly such ids, so this is the ordinary case rather than an attack: keep the signal, drop
    the provenance. An id belonging to somebody else is refused for the other reason — it would
    file this answer against a stranger's queue.
    """
    mine = _profile(app_client, "Ada")
    theirs = _profile(app_client, "Bo")
    track = app_client.post(f"/profiles/{mine}/queue", json={"size": 2}).json()["items"][0]["track"]["id"]
    borrowed = app_client.post(f"/profiles/{theirs}/queue", json={"size": 2}).json()["items"][0]["recommendation_id"]

    for rec_id in (borrowed, 10**6):
        r = app_client.post(
            f"/profiles/{mine}/feedback",
            json={"track_id": track, "kind": "like", "recommendation_id": rec_id},
        )
        assert r.status_code == 201, r.text

    rows = _feedback_rows(mine)
    assert len(rows) == 2 and [f.recommendation_id for f in rows] == [None, None]


def test_deleting_an_impression_keeps_the_signal_and_drops_only_the_link(app_client):
    """Checked here because the migration adds this constraint to a 560 MB database of real rows:
    an impression going away must set the link to NULL, never take the feedback with it."""
    from caracal.db import Recommendation, get_session

    pid = _profile(app_client)
    item = app_client.post(f"/profiles/{pid}/queue", json={"size": 2}).json()["items"][0]
    app_client.post(
        f"/profiles/{pid}/feedback",
        json={"track_id": item["track"]["id"], "kind": "like", "recommendation_id": item["recommendation_id"]},
    )
    assert [f.recommendation_id for f in _feedback_rows(pid)] == [item["recommendation_id"]]

    session = next(get_session())
    session.execute(delete(Recommendation).where(Recommendation.id == item["recommendation_id"]))
    session.commit()

    rows = _feedback_rows(pid)
    assert len(rows) == 1 and rows[0].kind == "like" and rows[0].recommendation_id is None


def test_a_play_reports_how_much_of_it_was_heard(app_client):
    """A play row used to carry only a start. Half a minute heard is a finished preview and an
    abandoned four-minute video, so the length that was on offer is recorded beside the time."""
    from caracal.db import Play, get_session

    pid = _profile(app_client)
    track = app_client.post(f"/profiles/{pid}/queue", json={"size": 2}).json()["items"][0]["track"]["id"]

    started = app_client.post(f"/profiles/{pid}/plays", json={"track_id": track, "video_id": "v1", "source": "youtube"})
    assert started.status_code == 201
    play_id = started.json()["play_id"]
    assert isinstance(play_id, int)

    r = app_client.patch(
        f"/profiles/{pid}/plays/{play_id}",
        json={"listened_ms": 91_000, "duration_ms": 214_000, "source": "youtube"},
    )
    assert r.status_code == 200 and r.json()["listened_ms"] == 91_000

    session = next(get_session())
    session.expire_all()
    row = session.get(Play, play_id)
    assert (row.listened_ms, row.duration_ms, row.source) == (91_000, 214_000, "youtube")


def test_a_second_report_for_the_same_play_cannot_shrink_what_was_heard(app_client):
    """The client reports on the way out of a song and again if the tab closes first, and the two
    arrive in either order. Keeping the larger makes a repeat harmless; taking the last one would
    let a stale report erase what was really heard."""
    from caracal.db import Play, get_session

    pid = _profile(app_client)
    track = app_client.post(f"/profiles/{pid}/queue", json={"size": 2}).json()["items"][0]["track"]["id"]
    play_id = app_client.post(f"/profiles/{pid}/plays", json={"track_id": track}).json()["play_id"]

    app_client.patch(f"/profiles/{pid}/plays/{play_id}", json={"listened_ms": 45_000})
    r = app_client.patch(f"/profiles/{pid}/plays/{play_id}", json={"listened_ms": 12_000})
    assert r.status_code == 200 and r.json()["listened_ms"] == 45_000

    session = next(get_session())
    session.expire_all()
    assert session.get(Play, play_id).listened_ms == 45_000


@pytest.mark.parametrize("listened", [-1, 6 * 60 * 60 * 1000 + 1])
def test_a_listening_time_that_cannot_be_true_is_refused(app_client, listened):
    """Nothing is heard for less than no time or for longer than the sitting it happened in. A
    client that confuses its units lands in a 422 rather than quietly poisoning the accounting."""
    pid = _profile(app_client)
    track = app_client.post(f"/profiles/{pid}/queue", json={"size": 2}).json()["items"][0]["track"]["id"]
    play_id = app_client.post(f"/profiles/{pid}/plays", json={"track_id": track}).json()["play_id"]

    r = app_client.patch(f"/profiles/{pid}/plays/{play_id}", json={"listened_ms": listened})
    assert r.status_code == 422


def test_one_listener_cannot_write_on_anothers_history(app_client):
    """The play is looked up inside the profile in the path, so a play id alone is not authority."""
    mine = _profile(app_client, "Ada")
    theirs = _profile(app_client, "Bo")
    track = app_client.post(f"/profiles/{theirs}/queue", json={"size": 2}).json()["items"][0]["track"]["id"]
    play_id = app_client.post(f"/profiles/{theirs}/plays", json={"track_id": track}).json()["play_id"]

    r = app_client.patch(f"/profiles/{mine}/plays/{play_id}", json={"listened_ms": 30_000})
    assert r.status_code == 404
