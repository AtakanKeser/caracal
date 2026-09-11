"""Sign in with Google: linking, merging, sessions and protected profiles."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from caracal import auth as authlib
from caracal.config import get_settings
from caracal.db import Profile, as_utc, get_session


@pytest.fixture()
def google(monkeypatch):
    """Pretend Google verified a token: the credential string doubles as the subject id."""
    settings = get_settings()
    monkeypatch.setattr(settings, "google_client_id", "client-id.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "session_secret", "test-secret-test-secret-test-secret-32b")

    def fake_verify(credential: str, settings=None):
        if not credential.startswith("good:"):
            raise authlib.AuthError("invalid Google token")
        sub = credential.removeprefix("good:").split("-0000")[0]
        return authlib.GoogleIdentity(
            sub=sub, email=f"{sub}@example.com", name=f"User {sub}", picture="https://p/x.jpg", locale="tr"
        )

    monkeypatch.setattr(authlib, "verify_google_id_token", fake_verify)
    return settings


def test_session_tokens_round_trip(google):
    token = authlib.issue_session("abc123")
    assert authlib.decode_session(token) == "abc123"
    assert authlib.decode_session("not-a-token") is None


def test_config_reports_client_id(app_client, google):
    assert app_client.get("/auth/config").json() == {"google_client_id": "client-id.apps.googleusercontent.com"}


def test_first_sign_in_attaches_the_anonymous_profile(app_client, google):
    anon = app_client.post("/profiles", json={"name": "Listener"}).json()
    app_client.post(f"/profiles/{anon['id']}/feedback", json={"track_id": "t000", "kind": "like"})
    r = app_client.post("/auth/google", json={"credential": "good:alice-sub-0000000000000000", "profile_id": anon["id"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["profile"]["id"] == anon["id"]  # same profile, now an account
    assert body["profile"]["signed_in"] is True and body["profile"]["name"] == "User alice-sub"
    assert body["profile"]["email"] == "alice-sub@example.com" and body["profile"]["stats"]["likes"] == 1
    token = body["token"]

    # the account is protected: no token → 403, right token → ok
    assert app_client.get(f"/profiles/{anon['id']}").status_code == 403
    assert app_client.get(f"/profiles/{anon['id']}", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert app_client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).json()["id"] == anon["id"]
    assert app_client.get("/auth/me").status_code == 401


def test_second_device_merges_into_the_existing_account(app_client, google):
    first = app_client.post("/auth/google", json={"credential": "good:bob-sub-0000000000000000"}).json()
    account_id = first["profile"]["id"]
    # on another device Bob listened anonymously, then signed in
    other = app_client.post("/profiles", json={"name": "Listener"}).json()
    app_client.post(f"/profiles/{other['id']}/feedback", json={"track_id": "t001", "kind": "like"})
    app_client.post(f"/profiles/{other['id']}/plays", json={"track_id": "t001"})
    r = app_client.post("/auth/google", json={"credential": "good:bob-sub-0000000000000000", "profile_id": other["id"]}).json()
    assert r["profile"]["id"] == account_id
    got = r["profile"]["stats"]
    assert {k: got[k] for k in ("likes", "dislikes", "plays")} == {"likes": 1, "dislikes": 0, "plays": 1}
    assert app_client.get(f"/profiles/{other['id']}").status_code == 404  # merged away


def test_bad_token_and_foreign_profile_are_rejected(app_client, google):
    assert app_client.post("/auth/google", json={"credential": "bad:nope-nope-nope-nope"}).status_code == 401
    carol = app_client.post("/auth/google", json={"credential": "good:carol-sub-0000000000000000"}).json()["profile"]
    # someone else cannot pass Carol's profile as "their anonymous profile" to merge it
    r = app_client.post(
        "/auth/google", json={"credential": "good:mallory-sub-0000000000000000", "profile_id": carol["id"]}
    ).json()
    assert r["profile"]["id"] != carol["id"]


def test_sign_in_is_off_without_a_client_id(app_client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "google_client_id", None)
    assert app_client.get("/auth/config").json() == {"google_client_id": None}
    assert app_client.post("/auth/google", json={"credential": "good:someone-someone-someone"}).status_code == 401


def _backdate(profile_id: str, by: timedelta, *columns: str) -> None:
    """Move a profile's stamps into the past, as if the listener had been away that long."""
    session = next(get_session())
    row = session.get(Profile, profile_id)
    for column in columns:
        setattr(row, column, as_utc(getattr(row, column)) - by)
    session.commit()


def test_restoring_a_session_starts_the_visit_for_the_set_put_aside(app_client, google):
    """At boot the client reads /auth/me next to the profile; both have to agree that the set was waiting."""
    signed = app_client.post("/auth/google", json={"credential": "good:dana-sub-0000000000000000"}).json()
    pid, auth = signed["profile"]["id"], {"Authorization": f"Bearer {signed['token']}"}
    assert app_client.put(f"/profiles/{pid}/held", json={"track_ids": ["t000"]}, headers=auth).status_code == 200
    _backdate(pid, timedelta(hours=12), "active_at", "visit_started_at", "held_at")

    assert app_client.get("/auth/me", headers=auth).json()["held"]["waiting"] is True
    assert app_client.get(f"/profiles/{pid}", headers=auth).json()["held"]["waiting"] is True


def test_signing_in_on_a_second_device_carries_the_set_without_calling_it_waiting(app_client, google):
    """A set put aside minutes ago as a guest was put aside in this visit, however long the account was away."""
    credential = "good:erin-sub-0000000000000000"
    account = app_client.post("/auth/google", json={"credential": credential}).json()["profile"]["id"]
    _backdate(account, timedelta(days=2), "active_at", "visit_started_at")
    guest = app_client.post("/profiles", json={"name": "Listener"}).json()["id"]
    app_client.get(f"/profiles/{guest}")
    app_client.put(f"/profiles/{guest}/held", json={"track_ids": ["t001"]})

    signed = app_client.post("/auth/google", json={"credential": credential, "profile_id": guest}).json()
    assert signed["profile"]["held"]["track_ids"] == ["t001"] and signed["profile"]["held"]["waiting"] is False
    auth = {"Authorization": f"Bearer {signed['token']}"}
    assert app_client.get(f"/profiles/{account}", headers=auth).json()["held"]["waiting"] is False


def test_a_set_waiting_on_the_account_stays_when_a_guest_signs_in(app_client, google):
    """What was put aside for the account is still waiting for it; a guest's newer set does not replace it."""
    credential = "good:fern-sub-0000000000000000"
    signed = app_client.post("/auth/google", json={"credential": credential}).json()
    account, auth = signed["profile"]["id"], {"Authorization": f"Bearer {signed['token']}"}
    app_client.put(f"/profiles/{account}/held", json={"track_ids": ["t000"]}, headers=auth)
    _backdate(account, timedelta(hours=12), "active_at", "visit_started_at", "held_at")
    guest = app_client.post("/profiles", json={"name": "Listener"}).json()["id"]
    app_client.get(f"/profiles/{guest}")
    app_client.put(f"/profiles/{guest}/held", json={"track_ids": ["t001"]})

    merged = app_client.post("/auth/google", json={"credential": credential, "profile_id": guest}).json()["profile"]
    held = merged["held"]
    assert held["track_ids"] == ["t000"] and held["waiting"] is True
    # "put aside yesterday" is counted from this answer's own clock, not from the account's last profile read
    assert datetime.fromisoformat(merged["stats"]["active_at"]) - datetime.fromisoformat(held["made_at"]) > timedelta(hours=11)
