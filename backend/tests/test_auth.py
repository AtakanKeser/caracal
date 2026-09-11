"""Sign in with Google: linking, merging, sessions and protected profiles."""

from __future__ import annotations

import pytest

from caracal import auth as authlib
from caracal.config import get_settings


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
