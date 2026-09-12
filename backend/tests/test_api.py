import pytest


def _profile(client, name="Ada", locale=None):
    r = client.post("/profiles", json={"name": name, "locale": locale})
    assert r.status_code == 201, r.text
    return r.json()


def test_locale_is_stored_and_editable(app_client):
    """The locale is kept for the preview store front; it no longer seeds a region preference.

    The old assertion here ("turkish in regions and korean not in") tested the seeding that was
    removed on 2026-09-12, and had become flaky besides: 2 of 10 runs failed, because with nothing
    pricing a language the six slots fall to the popularity draw.
    """
    p = _profile(app_client, "Ayşe", locale="tr-TR")
    assert p["locale"] == "tr-TR"
    # onboarding can set the locale later for profiles created before it existed
    p2 = _profile(app_client, "Bob")
    r = app_client.put(
        f"/profiles/{p2['id']}/onboarding",
        json={"locale": "ko-KR", "families": [], "decades": [], "moods": [], "seed_track_ids": []},
    )
    assert r.json()["locale"] == "ko-KR"
    r = app_client.patch(f"/profiles/{p2['id']}", json={"locale": "de-DE"})
    assert r.status_code == 200 and r.json()["locale"] == "de-DE" and r.json()["name"] == "Bob"


def test_health(app_client):
    r = app_client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["catalog_size"] == 48 and body["interpreter"] == "rules" and body["youtube"] == "fake"


def test_profile_lifecycle_and_onboarding(app_client):
    p = _profile(app_client)
    assert p["name"] == "Ada" and p["onboarding"] is None
    r = app_client.put(
        f"/profiles/{p['id']}/onboarding",
        json={
            "families": ["jazz", "nonsense"],
            "decades": [1960, 1990],
            "moods": ["Calm"],
            "seed_track_ids": ["t100", "missing"],
        },
    )
    assert r.status_code == 200
    ob = r.json()["onboarding"]
    assert ob == {"families": ["jazz"], "decades": [1960, 1990], "moods": ["calm"], "seed_track_ids": ["t100"]}
    assert app_client.get("/profiles/nope").status_code == 404


def test_queue_feedback_and_history(app_client):
    p = _profile(app_client)
    q = app_client.post(f"/profiles/{p['id']}/queue", json={"size": 5}).json()
    assert len(q["items"]) == 5 and q["cold_start"] is True
    first = q["items"][0]["track"]["id"]

    assert app_client.post(f"/profiles/{p['id']}/plays", json={"track_id": first, "video_id": "v1"}).status_code == 201
    assert app_client.post(f"/profiles/{p['id']}/feedback", json={"track_id": first, "kind": "like"}).status_code == 201
    r = app_client.post(
        f"/profiles/{p['id']}/feedback", json={"track_id": first, "kind": "skip", "position_s": 30, "duration_s": 120}
    )
    assert r.status_code == 201
    assert (
        app_client.post(f"/profiles/{p['id']}/feedback", json={"track_id": first, "kind": "skip", "progress": 1.5}).status_code
        == 422
    )
    assert app_client.post(f"/profiles/{p['id']}/feedback", json={"track_id": first, "kind": "meh"}).status_code == 400
    assert app_client.post(f"/profiles/{p['id']}/feedback", json={"track_id": "zzz", "kind": "like"}).status_code == 404

    hist = app_client.get(f"/profiles/{p['id']}/history").json()
    assert len(hist) == 1 and hist[0]["track"]["id"] == first and hist[0]["feedback"] == "like"
    # timestamps are explicit UTC so browsers in other zones do not show "3 hours ago"
    assert hist[0]["played_at"].endswith(("+00:00", "Z")) and p["created_at"].endswith(("+00:00", "Z"))

    stats = app_client.get(f"/profiles/{p['id']}").json()["stats"]
    assert {k: stats[k] for k in ("likes", "dislikes", "plays")} == {"likes": 1, "dislikes": 0, "plays": 1}

    # a liked track is no longer cold-start, and recently played tracks are not queued again
    q2 = app_client.post(f"/profiles/{p['id']}/queue", json={"size": 10}).json()
    assert q2["cold_start"] is False
    assert first not in {it["track"]["id"] for it in q2["items"]}


def test_command_recommend_sets_steering_filters(app_client):
    p = _profile(app_client)
    r = app_client.post(f"/profiles/{p['id']}/command", json={"message": "play some 90s rock"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["intent"]["kind"] == "recommend" and body["intent"]["provider"] == "rules"
    assert body["queue"]["label"] == "rock · 1990–1999"
    assert all(it["track"]["families"] == ["rock"] for it in body["queue"]["items"])
    prof = app_client.get(f"/profiles/{p['id']}").json()
    assert prof["active_label"] == "rock · 1990–1999"

    # the steering filters persist for plain queue requests …
    q = app_client.post(f"/profiles/{p['id']}/queue", json={}).json()
    assert q["label"] == "rock · 1990–1999"
    # … until reset
    r = app_client.post(f"/profiles/{p['id']}/command", json={"message": "surprise me"})
    assert r.json()["intent"]["kind"] == "reset"
    assert app_client.get(f"/profiles/{p['id']}").json()["active_label"] is None


def test_command_control_play_and_chat(app_client):
    p = _profile(app_client)
    r = app_client.post(f"/profiles/{p['id']}/command", json={"message": "skip"}).json()
    assert r["intent"] == {
        "kind": "control",
        "action": "skip",
        "reply": "Skipping.",
        "filters": [],
        "query": None,
        "provider": "rules",
        "llm_remaining_today": None,
    }
    assert r["queue"] is None

    r = app_client.post(f"/profiles/{p['id']}/command", json={"message": "play tarkan anthem"}).json()
    assert r["intent"]["kind"] == "play"
    assert r["queue"]["items"][0]["track"]["primary_artist"] == "Tarkan"
    assert len({it["track"]["primary_artist"] for it in r["queue"]["items"]}) == len(r["queue"]["items"])

    r = app_client.post(f"/profiles/{p['id']}/command", json={"message": "play zzzz qqqq"}).json()
    assert r["intent"]["kind"] == "chat" and "couldn't find" in r["intent"]["reply"]

    r = app_client.post(f"/profiles/{p['id']}/command", json={"message": "hello"}).json()
    assert r["intent"]["kind"] == "chat" and r["queue"] is None


def test_catalog_endpoints_and_video_resolution(app_client, fake_resolver):
    fams = app_client.get("/catalog/families").json()
    assert fams[0]["count"] == 12 and {f["name"] for f in fams} >= {"pop", "rock"}
    assert app_client.get("/catalog/search", params={"q": "daft"}).json()[0]["primary_artist"] == "Daft Punk"
    assert app_client.get("/catalog/tracks/t000").json()["name"] == "Queen anthem"
    assert app_client.get("/catalog/tracks/nope").status_code == 404

    v = app_client.get("/catalog/tracks/t000/video").json()
    assert v["video_id"].endswith("_ok") and v["source"] == "fake"
    # cached: a second call does not hit the resolver
    app_client.get("/catalog/tracks/t000/video")
    assert len(fake_resolver.calls) == 1

    # reporting the video unplayable finds a different one and remembers the bad id
    v2 = app_client.post("/catalog/tracks/t000/video/unplayable", json={"video_id": v["video_id"]}).json()
    assert v2["video_id"] != v["video_id"]
    assert len(fake_resolver.calls) == 2


def test_relax_note_says_what_gave_way():
    from caracal.routers.command import relax_note

    assert relax_note([], 8, 8) is None
    assert relax_note(["valence", "tempo"], 8, 8) == "(I loosened mood, tempo to find enough songs.)"
    assert relax_note(["recent"], 8, 8) == "(some of these you heard recently.)"
    assert relax_note([], 3, 8) == "(only 3 match.)"
    assert relax_note([], 0, 8) == "(nothing in the catalog matches all of that.)"


def test_every_queue_is_logged_as_impressions(app_client):
    """What was recommended, where and from which path is recorded, so outcomes can be joined later."""
    from sqlalchemy import select

    from caracal.db import Recommendation, get_session

    pid = app_client.post("/profiles", json={"name": "Logged"}).json()["id"]
    q = app_client.post(f"/profiles/{pid}/queue", json={"size": 4, "exclude_ids": []}).json()
    assert q["queue_id"]
    session = next(get_session())
    rows = session.execute(select(Recommendation).where(Recommendation.queue_id == q["queue_id"])).scalars().all()
    assert [r.position for r in rows] == list(range(len(q["items"])))
    assert [r.track_id for r in rows] == [it["track"]["id"] for it in q["items"]]
    assert {r.source for r in rows} == {"queue"} and all(r.profile_id == pid for r in rows)

    c = app_client.post(f"/profiles/{pid}/command", json={"message": "sad jazz"}).json()
    cq = c["queue"]
    rows = session.execute(select(Recommendation).where(Recommendation.queue_id == cq["queue_id"])).scalars().all()
    assert rows and {r.source for r in rows} == {"command"} and rows[0].label == cq["label"]


def test_the_answer_carries_the_whole_request(app_client, monkeypatch):
    """A preference the model inferred and a thing the listener wants kept out are part of what was
    understood; if they only reach the queue and never the answer, nobody can explain the queue."""
    from caracal import deps
    from caracal.interpreter.schema import Filter, Intent

    class Planner:
        name, model, system = "planner", "p-1", "prompt"

        def interpret(self, text: str, context: str = "") -> Intent:
            return Intent(
                kind="recommend",
                filters=[Filter(feature="genre", op="=", value="rock")],
                soft=[Filter(feature="energy", op=">", value=0.7)],
                exclude=[Filter(feature="genre", op="=", value="metal")],
                description="loud rock songs",
                reply="Rock coming up.",
            )

    interpreter = deps.get_interpreter()
    monkeypatch.setattr(interpreter, "llm", Planner())
    pid = app_client.post("/profiles", json={"name": "Whole"}).json()["id"]
    intent = app_client.post(f"/profiles/{pid}/command", json={"message": "loud rock, no metal please"}).json()["intent"]

    by_feature = {(f["feature"], bool(f.get("soft")), bool(f.get("exclude"))) for f in intent["filters"]}
    assert ("genre", False, False) in by_feature  # stated
    assert ("energy", True, False) in by_feature  # inferred: a lean
    assert ("genre", False, True) in by_feature  # kept out


def test_the_reply_admits_what_it_could_not_do():
    from caracal.routers.command import relax_note

    assert relax_note([], 8, 8, ["mood_colour"]) == "(I have no way to filter by mood_colour.)"
    assert relax_note(["valence"], 3, 8, ["key_signature"]) == (
        "(I have no way to filter by key_signature; I loosened mood to find enough songs; only 3 match.)"
    )


def test_the_label_says_what_was_asked_for():
    """A request with nothing but a description used to be labelled "anything"."""
    from caracal.routers.command import request_label

    assert request_label([{"feature": "genre", "op": "=", "value": "rock"}], "loud rock") == "rock"
    assert request_label([{"feature": "valence", "op": "<", "value": 0.4, "soft": True}], "songs about a breakup") == (
        "songs about a breakup"
    )
    assert request_label([], "") is None


def test_resetting_the_taste_keeps_the_listener(app_client, catalog):
    """Everything the DJ was taught goes; who was teaching it stays, and so does what they chose
    at the start, because they chose that on purpose."""
    from sqlalchemy import select

    from caracal.db import Feedback, Play, Profile, Recommendation, get_session

    pid = app_client.post("/profiles", json={"name": "Forget me"}).json()["id"]
    app_client.put(
        f"/profiles/{pid}/onboarding",
        json={"families": ["jazz"], "decades": [], "moods": [], "seed_track_ids": []},
    )
    queue = app_client.post(f"/profiles/{pid}/queue", json={"size": 3, "exclude_ids": []}).json()
    track = queue["items"][0]["track"]["id"]
    app_client.post(f"/profiles/{pid}/feedback", json={"track_id": track, "kind": "like", "source": "preview"})
    app_client.post(f"/profiles/{pid}/plays", json={"track_id": track})
    app_client.post(f"/profiles/{pid}/command", json={"message": "sad jazz"})

    session = next(get_session())
    counts = lambda: [  # noqa: E731
        len(session.execute(select(t).where(t.profile_id == pid)).scalars().all()) for t in (Feedback, Play, Recommendation)
    ]
    assert all(c > 0 for c in counts())

    after = app_client.delete(f"/profiles/{pid}/taste")
    assert after.status_code == 200 and after.json()["id"] == pid
    session.expire_all()
    assert counts() == [0, 0, 0]
    profile = session.execute(select(Profile).where(Profile.id == pid)).scalar_one()
    assert profile.onboarding["families"] == ["jazz"]  # their own choice, kept
    assert (profile.active_filters, profile.active_picks, profile.recent_requests) == (None, None, None)
    assert app_client.post(f"/profiles/{pid}/queue", json={"size": 3, "exclude_ids": []}).json()["cold_start"] is True


def test_the_profile_remembers_the_gap_between_visits(app_client):
    """Without two stamps nothing can tell a coffee break from three days away, and every
    "since you were last here" line is a recap of the listener's own last session."""
    from datetime import timedelta

    from caracal.db import Profile, get_session, utcnow
    from caracal.routers.profiles import VISIT_GAP

    pid = app_client.post("/profiles", json={"name": "returner"}).json()["id"]
    first = app_client.get(f"/profiles/{pid}").json()["stats"]
    assert first["last_seen_at"] is not None
    assert first["previous_seen_at"] is None and first["away_seconds"] is None

    # coming straight back is the same visit
    same = app_client.get(f"/profiles/{pid}").json()["stats"]
    assert same["previous_seen_at"] is None

    # three days later is not
    session = next(get_session())
    row = session.get(Profile, pid)
    row.last_seen_at = utcnow() - VISIT_GAP - timedelta(days=3)
    session.commit()
    back = app_client.get(f"/profiles/{pid}").json()["stats"]
    assert back["previous_seen_at"] is not None
    assert back["away_seconds"] > 3 * 24 * 3600


def test_a_set_only_counts_as_waiting_if_it_was_put_aside_before_this_visit(app_client):
    """A browser can always claim a set it made a minute ago was there all along; the server cannot."""
    from datetime import timedelta

    from caracal.db import Profile, get_session, utcnow
    from caracal.routers.profiles import VISIT_GAP

    pid = app_client.post("/profiles", json={"name": "ledge"}).json()["id"]
    app_client.get(f"/profiles/{pid}")
    held = app_client.put(f"/profiles/{pid}/held", json={"track_ids": ["t000", "t001"], "note": "for next time"}).json()["held"]
    assert held["track_ids"] == ["t000", "t001"]
    assert held["waiting"] is False  # made in this very visit

    session = next(get_session())
    row = session.get(Profile, pid)
    earlier = utcnow() - VISIT_GAP - timedelta(hours=8)
    row.last_seen_at = earlier
    row.held_at = earlier - timedelta(minutes=1)  # put aside just before that visit ended
    session.commit()
    back = app_client.get(f"/profiles/{pid}").json()["held"]
    assert back["waiting"] is True
    assert back["made_at"] is not None


def test_a_song_asked_for_by_name_is_what_the_next_message_can_point_at(app_client, catalog):
    """ "Tarkan Şımarık çal" and then "buna benzer şeyler çal": until the player reports the play, the
    second message had nothing to point at. The song asked for is part of the conversation for as long
    as its queue is the current one."""
    from sqlalchemy import select

    from caracal.db import Profile, get_session
    from caracal.routers.command import conversation_context

    pid = app_client.post("/profiles", json={"name": "Play then more like it"}).json()["id"]
    played = app_client.post(f"/profiles/{pid}/command", json={"message": "play tarkan anthem"}).json()
    song = played["queue"]["items"][0]["track"]
    session = next(get_session())
    profile = session.execute(select(Profile).where(Profile.id == pid)).scalar_one()
    line = f"Asked to play just now: {song['name']} by {song['primary_artist']}"
    assert line in conversation_context(catalog, session, profile)

    app_client.post(f"/profiles/{pid}/command", json={"message": "sad jazz"})  # a new request replaces it
    session.expire_all()
    assert "Asked to play just now" not in conversation_context(catalog, session, profile)


@pytest.fixture()
def clock(monkeypatch):
    """The server's clock, moved by hand: whether a set was waiting is a matter of hours between requests."""
    from datetime import UTC, datetime

    from caracal.routers import profiles

    now = [datetime(2026, 9, 10, 20, 0, tzinfo=UTC)]
    monkeypatch.setattr(profiles, "utcnow", lambda: now[0])  # touch_visit, mark_active, put_held, play_held
    return now


def test_a_set_put_aside_late_in_a_sitting_is_waiting_next_visit(app_client, clock):
    """A sitting that plays and likes before a set is put aside is still one visit, and the next one
    starts after it; the last profile read of the old sitting has nothing to do with it."""
    from datetime import timedelta

    t0 = clock[0]
    pid = app_client.post("/profiles", json={"name": "late"}).json()["id"]
    app_client.get(f"/profiles/{pid}")
    clock[0] = t0 + timedelta(minutes=30)
    assert app_client.post(f"/profiles/{pid}/plays", json={"track_id": "t000"}).status_code == 201
    clock[0] = t0 + timedelta(minutes=60)
    assert app_client.post(f"/profiles/{pid}/feedback", json={"track_id": "t000", "kind": "like"}).status_code == 201
    clock[0] = t0 + timedelta(minutes=100)
    put = app_client.put(f"/profiles/{pid}/held", json={"track_ids": ["t010", "t020"]}).json()["held"]
    assert put["waiting"] is False and put["played_at"] is None
    clock[0] = t0 + timedelta(minutes=130)
    assert app_client.post(f"/profiles/{pid}/plays", json={"track_id": "t030"}).status_code == 201

    clock[0] = t0 + timedelta(minutes=160, hours=12)
    back = app_client.get(f"/profiles/{pid}").json()["held"]
    assert back["waiting"] is True
    assert back["track_ids"] == ["t010", "t020"] and back["made_at"] == put["made_at"]


def test_a_set_is_not_waiting_while_the_sitting_that_wrote_it_goes_on(app_client, clock):
    """Plays keep a sitting going. Two hours of listening after a set was put aside is not a new visit,
    however long ago the profile was last read."""
    from datetime import timedelta

    t0 = clock[0]
    pid = app_client.post("/profiles", json={"name": "sitting"}).json()["id"]
    app_client.get(f"/profiles/{pid}")
    clock[0] = t0 + timedelta(minutes=10)
    app_client.put(f"/profiles/{pid}/held", json={"track_ids": ["t000"]})
    for minutes, track in ((40, "t010"), (70, "t020"), (100, "t030")):
        clock[0] = t0 + timedelta(minutes=minutes)
        assert app_client.post(f"/profiles/{pid}/plays", json={"track_id": track}).status_code == 201

    clock[0] = t0 + timedelta(minutes=120)
    assert app_client.get(f"/profiles/{pid}").json()["held"]["waiting"] is False


def test_likes_and_sets_composed_for_later_keep_a_sitting_going(app_client, clock):
    """Plays are not the only sign of a listener. Without the like and the set composed for later, an hour
    of liking with nothing played would read as a new visit, and the set put aside minutes into it as waiting."""
    from datetime import timedelta

    t0 = clock[0]
    pid = app_client.post("/profiles", json={"name": "liking"}).json()["id"]
    app_client.get(f"/profiles/{pid}")
    clock[0] = t0 + timedelta(minutes=10)
    app_client.put(f"/profiles/{pid}/held", json={"track_ids": ["t000"]})
    clock[0] = t0 + timedelta(minutes=40)
    assert app_client.post(f"/profiles/{pid}/feedback", json={"track_id": "t010", "kind": "like"}).status_code == 201
    clock[0] = t0 + timedelta(minutes=80)
    later = app_client.post(f"/profiles/{pid}/queue", json={"size": 8, "exclude_ids": ["t010"], "for_later": True})
    assert later.status_code == 200, later.text

    clock[0] = t0 + timedelta(minutes=120)
    assert app_client.get(f"/profiles/{pid}").json()["held"]["waiting"] is False


def test_a_waiting_set_is_only_replaced_by_a_client_that_showed_it(app_client, clock):
    """A tab left open overnight must not overwrite last night's set with tonight's before anyone saw it."""
    from datetime import timedelta

    pid = app_client.post("/profiles", json={"name": "guarded"}).json()["id"]
    url = f"/profiles/{pid}/held"
    app_client.get(f"/profiles/{pid}")
    made = app_client.put(url, json={"track_ids": ["t000"]}).json()["held"]["made_at"]
    clock[0] += timedelta(hours=12)
    assert app_client.get(f"/profiles/{pid}").json()["held"]["waiting"] is True

    assert app_client.put(url, json={"track_ids": ["t001"]}).status_code == 409
    still = app_client.get(f"/profiles/{pid}").json()["held"]
    assert still["track_ids"] == ["t000"] and still["waiting"] is True
    assert app_client.put(url, json={"track_ids": ["t001"], "replaces": "2020-01-01T00:00:00Z"}).status_code == 409

    replaced = app_client.put(url, json={"track_ids": ["t001"], "replaces": made})
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["held"]["track_ids"] == ["t001"] and replaced.json()["held"]["waiting"] is False


def test_playing_the_set_serves_it_in_order_logs_it_and_stops_it_waiting(app_client, clock):
    """The set is shown when it is played, so that is when it becomes impressions. A song disliked since
    it was put aside does not come back, and a set that was played is never offered again."""
    from datetime import timedelta

    from sqlalchemy import select

    from caracal.db import Recommendation, get_session
    from caracal.recommender import SEED_HIT_REASON

    pid = app_client.post("/profiles", json={"name": "player"}).json()["id"]
    # a reason that spoke of the request of that evening is not repeated on a later one
    reasons = {"t000": "close to your overall taste", "t020": SEED_HIT_REASON}
    context = {"reasons": reasons, "explore": ["t000"]}
    body = {"track_ids": ["t020", "nope", "t000", "t010", "t020"], "context": context}
    stored = app_client.put(f"/profiles/{pid}/held", json=body).json()["held"]
    assert stored["track_ids"] == ["t020", "t000", "t010"]
    app_client.post(f"/profiles/{pid}/feedback", json={"track_id": "t010", "kind": "dislike"})
    clock[0] += timedelta(hours=12)
    held = app_client.get(f"/profiles/{pid}").json()["held"]
    assert held["waiting"] is True

    r = app_client.post(f"/profiles/{pid}/held/play", json={"made_at": held["made_at"]})
    assert r.status_code == 200, r.text
    q = r.json()
    assert [it["track"]["id"] for it in q["items"]] == ["t020", "t000"]
    assert [it["reason"] for it in q["items"]] == ["put aside for you", "close to your overall taste"]
    assert [it["explore"] for it in q["items"]] == [False, True]
    assert q["label"] == "Put aside for you" and q["queue_id"]
    session = next(get_session())
    rows = (
        session.execute(select(Recommendation).where(Recommendation.queue_id == q["queue_id"]).order_by(Recommendation.id))
        .scalars()
        .all()
    )
    assert {row.source for row in rows} == {"held"} and [row.position for row in rows] == [0, 1]

    after = app_client.get(f"/profiles/{pid}").json()["held"]
    assert after["waiting"] is False and after["played_at"] is not None
    assert after["track_ids"] == ["t020", "t000", "t010"]
    clock[0] += timedelta(hours=12)
    assert app_client.get(f"/profiles/{pid}").json()["held"]["waiting"] is False
    assert app_client.put(f"/profiles/{pid}/held", json={"track_ids": ["t030"]}).json()["held"]["played_at"] is None


def test_playing_a_changed_set_is_refused_and_an_unplayable_set_is_retired(app_client, clock):
    """An offer that no longer matches the stored set is refused rather than played as something else;
    a set with nothing left to play still counts as played, so it is not offered again."""
    from datetime import timedelta

    from sqlalchemy import select

    from caracal.db import Recommendation, get_session

    pid = app_client.post("/profiles", json={"name": "changed"}).json()["id"]
    play = f"/profiles/{pid}/held/play"
    assert app_client.post(play, json={"made_at": "2026-01-01T00:00:00Z"}).status_code == 409  # nothing put aside

    app_client.get(f"/profiles/{pid}")
    made = app_client.put(f"/profiles/{pid}/held", json={"track_ids": ["t000"]}).json()["held"]["made_at"]
    clock[0] += timedelta(hours=12)
    assert app_client.get(f"/profiles/{pid}").json()["held"]["waiting"] is True
    assert app_client.post(play, json={"made_at": "2020-01-01T00:00:00Z"}).status_code == 409
    session = next(get_session())
    shown = select(Recommendation).where(Recommendation.profile_id == pid, Recommendation.source == "held")
    assert session.execute(shown).scalars().all() == []
    assert app_client.get(f"/profiles/{pid}").json()["held"]["waiting"] is True

    app_client.post(f"/profiles/{pid}/feedback", json={"track_id": "t000", "kind": "dislike"})
    r = app_client.post(play, json={"made_at": made})
    assert r.status_code == 200, r.text
    assert r.json()["items"] == [] and r.json()["queue_id"] is None
    after = app_client.get(f"/profiles/{pid}").json()["held"]
    assert after["waiting"] is False and after["played_at"] is not None


def test_put_held_keeps_catalog_ids_once_and_bounds_its_input(app_client):
    """What is put aside is a short list of songs the catalog has, with a short note; nothing else fits."""
    pid = app_client.post("/profiles", json={"name": "bounded"}).json()["id"]
    url = f"/profiles/{pid}/held"
    kept = app_client.put(url, json={"track_ids": ["t001", "nope", "t001", "t000"]}).json()["held"]
    assert kept["track_ids"] == ["t001", "t000"]
    for body in (
        {"track_ids": [f"t{n:03d}" for n in range(51)]},
        {"track_ids": ["t000"], "note": "n" * 301},
        {"track_ids": ["t000"], "context": {"x": "a" * 5000}},
        {"track_ids": ["t" * 65]},
    ):
        assert app_client.put(url, json=body).status_code == 422, body
    assert app_client.put(url, json={"track_ids": []}).json()["held"] is None


def test_a_queue_for_later_is_not_logged_as_impressions(app_client):
    """A set composed to be put aside is not in front of anyone yet; it becomes impressions when played."""
    from sqlalchemy import func, select

    from caracal.db import Recommendation, get_session

    pid = app_client.post("/profiles", json={"name": "later"}).json()["id"]
    app_client.post(f"/profiles/{pid}/queue", json={"size": 4})
    session = next(get_session())
    logged = select(func.count()).select_from(Recommendation).where(Recommendation.profile_id == pid)
    before = session.scalar(logged)
    assert before > 0

    q = app_client.post(f"/profiles/{pid}/queue", json={"size": 4, "exclude_ids": ["t000"], "for_later": True}).json()
    assert session.scalar(logged) == before
    assert q["queue_id"] is None and q["items"]
    assert "t000" not in {it["track"]["id"] for it in q["items"]}


def test_tracks_by_id_keep_order_and_leave_out_the_missing(app_client):
    """A set put aside is looked up in one request, in the order it was kept, without what the catalog lost."""
    ids = [("ids", "t002"), ("ids", "gone"), ("ids", "t000"), ("ids", "t002")]
    assert [t["id"] for t in app_client.get("/catalog/tracks", params=ids).json()] == ["t002", "t000"]
    assert app_client.get("/catalog/tracks").json() == []
    assert app_client.get("/catalog/tracks", params=[("ids", f"t{n:03d}") for n in range(51)]).status_code == 422


def test_resetting_the_taste_forgets_the_set_put_aside(app_client):
    """The set was chosen from everything the reset forgets."""
    pid = app_client.post("/profiles", json={"name": "clean slate"}).json()["id"]
    assert app_client.put(f"/profiles/{pid}/held", json={"track_ids": ["t000"]}).json()["held"] is not None
    assert app_client.delete(f"/profiles/{pid}/taste").json()["held"] is None
