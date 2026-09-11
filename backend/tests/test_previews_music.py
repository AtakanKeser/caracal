"""Previews (iTunes), Apple Music tokens, plans and source-aware feedback."""

from __future__ import annotations

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from caracal import music
from caracal.config import get_settings
from caracal.previews import PreviewCandidate, big_artwork, country_for, pick_best


def test_country_for_locales():
    assert country_for("tr-TR") == "tr"
    assert country_for("en-US") == "us"
    assert country_for("pt") == "br"
    assert country_for("tr") == "tr"
    assert country_for(None) == "us"
    assert country_for("xx-YY") == "yy"


def test_big_artwork():
    assert big_artwork("https://x/100x100bb.jpg") == "https://x/600x600bb.jpg"
    assert big_artwork(None) is None


def test_pick_best_prefers_the_real_song_and_rejects_covers(catalog):
    track = catalog.get("t000")  # "Queen anthem" by Queen
    dur = int(track.duration_ms / 1000)
    cands = [
        PreviewCandidate("itunes", 1, "Queen anthem (Karaoke Version)", "Karaoke Kings", dur, "p1", None, None),
        PreviewCandidate("itunes", 2, "Queen anthem", "Queen", dur, "p2", "art", "url"),
        PreviewCandidate("itunes", 3, "Radiohead anthem", "Radiohead", dur, "p3", None, None),
    ]
    assert pick_best(track, cands).apple_id == 2
    assert PreviewCandidate("deezer", 9, "x", "y", None, "p", None, None).apple_id is None
    assert pick_best(track, [cands[0], cands[2]]) is None
    assert pick_best(track, []) is None


def test_apple_developer_token_is_a_valid_es256_jwt(monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    s = get_settings()
    monkeypatch.setattr(s, "apple_team_id", "TEAM123456")
    monkeypatch.setattr(s, "apple_musickit_key_id", "KEY1234567")
    monkeypatch.setattr(s, "apple_musickit_private_key", pem.replace("\n", "\\n"))  # as it would sit in .env
    music.reset_token_cache()
    assert music.apple_music_configured(s)
    token, exp = music.apple_developer_token(s)
    public = key.public_key()
    claims = jwt.decode(token, public, algorithms=["ES256"])
    assert claims["iss"] == "TEAM123456" and claims["exp"] == exp
    assert jwt.get_unverified_header(token)["kid"] == "KEY1234567"
    assert music.apple_developer_token(s)[0] == token  # cached
    music.reset_token_cache()


def test_music_config_and_token_endpoint(app_client):
    cfg = app_client.get("/music/config").json()
    assert cfg == {"previews": "itunes", "youtube": True, "apple_music": False, "affiliate_token": None}
    assert app_client.get("/health").json()["previews"] == "fake-itunes"
    assert app_client.get("/music/apple/developer-token").status_code == 503
    assert app_client.get("/health").json()["apple_music"] is False


def test_preview_endpoint_resolves_and_caches(app_client, fake_previews):
    v = app_client.get("/catalog/tracks/t000/preview", params={"country": "tr"})
    assert v.status_code == 200, v.text
    body = v.json()
    assert body["preview_url"].endswith(".m4a") and body["apple_track_id"] == 1001 and body["country"] == "tr"
    assert body["artwork_url"].endswith("600x600bb.jpg")
    app_client.get("/catalog/tracks/t000/preview", params={"country": "tr"})
    assert fake_previews.calls == [("Queen - Queen anthem", "tr")]
    # a different storefront is a different cache entry
    app_client.get("/catalog/tracks/t000/preview", params={"country": "us"})
    assert len(fake_previews.calls) == 2
    assert app_client.get("/catalog/tracks/nope/preview").status_code == 404


def test_free_plan_meters_llm_commands(app_client, monkeypatch):
    from caracal import deps

    settings = get_settings()
    monkeypatch.setattr(settings, "free_llm_commands_per_day", 2)

    class FakeLLM:
        name = "fake-llm"
        calls = 0

        def interpret(self, text, context=""):
            from caracal.interpreter.schema import Intent

            FakeLLM.calls += 1
            return Intent(kind="chat", reply="from the llm")

    deps.get_interpreter().llm = FakeLLM()
    try:
        p = app_client.post("/profiles", json={"name": "Meter"}).json()
        assert p["plan"] == {"name": "free", "llm_limit_per_day": 2, "llm_remaining_today": 2}
        replies = []
        for i in range(3):
            # distinct messages: repeating one would be served from the intent cache for free
            r = app_client.post(
                f"/profiles/{p['id']}/command", json={"message": f"something long enough to skip the fast path {i}"}
            ).json()
            replies.append((r["intent"]["reply"], r["intent"]["llm_remaining_today"]))
        assert replies[0] == ("from the llm", 1) and replies[1] == ("from the llm", 0)
        assert replies[2][1] == 0 and replies[2][0] != "from the llm"  # rules took over
        assert FakeLLM.calls == 2
        assert app_client.get(f"/profiles/{p['id']}").json()["plan"]["llm_remaining_today"] == 0
    finally:
        deps.get_interpreter().llm = None


def test_feedback_source_is_stored_and_preview_completions_are_weak(app_client):
    from sqlalchemy import select

    from caracal import db as db_mod
    from caracal.recommender import SIGNAL_WEIGHTS

    p = app_client.post("/profiles", json={"name": "Src"}).json()
    r = app_client.post(f"/profiles/{p['id']}/feedback", json={"track_id": "t000", "kind": "complete", "source": "preview"})
    assert r.status_code == 201
    with db_mod._SessionLocal() as session:
        row = session.execute(select(db_mod.Feedback).where(db_mod.Feedback.profile_id == p["id"])).scalar_one()
        assert row.source == "preview"
    assert SIGNAL_WEIGHTS["preview_complete"] < SIGNAL_WEIGHTS["complete"]


def test_rate_limited_itunes_falls_back_to_deezer_and_never_poisons_the_cache(catalog, tmp_path):
    from sqlalchemy import select

    from caracal import db as db_mod
    from caracal.previews import PreviewService, PreviewUnavailableNow, RateLimited

    class Limited:
        name = "itunes"

        def search(self, track, country, limit=6):
            raise RateLimited("429")

    class Deezer:
        name = "deezer"

        def __init__(self, ok=True):
            self.ok = ok

        def search(self, track, country, limit=6):
            if not self.ok:
                raise RateLimited("quota")
            return [
                PreviewCandidate(
                    "deezer",
                    77,
                    track.name,
                    track.primary_artist,
                    int(track.duration_ms / 1000),
                    "https://d/p.mp3",
                    "https://d/c.jpg",
                    "https://deezer/77",
                )
            ]

    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'pv.sqlite3'}")
    track = catalog.get("t000")
    with db_mod._SessionLocal() as session:
        link = PreviewService(resolvers=[Limited(), Deezer()]).resolve(track, "tr", session)
        assert link.provider == "deezer" and link.apple_track_id is None and link.link_url == "https://deezer/77"
        # both providers limited: a temporary failure, nothing cached
        try:
            PreviewService(resolvers=[Limited(), Deezer(ok=False)]).resolve(catalog.get("t001"), "tr", session)
            raise AssertionError("expected PreviewUnavailableNow")
        except PreviewUnavailableNow:
            pass
        assert session.execute(select(db_mod.PreviewLink).where(db_mod.PreviewLink.track_id == "t001")).first() is None


def test_preview_endpoint_reports_temporary_outage_as_503(app_client, fake_previews, monkeypatch):
    from caracal.previews import RateLimited

    def limited(track, country, limit=6):
        raise RateLimited("429")

    monkeypatch.setattr(fake_previews, "search", limited)
    r = app_client.get("/catalog/tracks/t001/preview", params={"country": "us"})
    assert r.status_code == 503 and r.headers.get("retry-after") == "5"


def test_an_expired_deezer_clip_is_looked_up_again():
    """Deezer signs its URLs and they stop serving after about a quarter of an hour, so a cached
    one may be remembered but not handed out."""
    from datetime import timedelta

    from caracal.db import PreviewLink, utcnow
    from caracal.previews import FRESH_FOR, is_stale

    fresh = PreviewLink(
        track_id="t000",
        country="us",
        provider="deezer",
        preview_url="https://cdn.deezer.com/fresh.mp3",
        resolved_at=utcnow(),
        unavailable=False,
    )
    stale = PreviewLink(
        track_id="t001",
        country="us",
        provider="deezer",
        preview_url="https://cdn.deezer.com/stale.mp3",
        resolved_at=utcnow() - FRESH_FOR - timedelta(minutes=1),
        unavailable=False,
    )
    old_itunes = PreviewLink(
        track_id="t002",
        country="us",
        provider="itunes",
        preview_url="https://audio-ssl.itunes.apple.com/old.m4a",
        resolved_at=utcnow() - timedelta(days=30),
        unavailable=False,
    )
    assert not is_stale(fresh)
    assert is_stale(stale)
    assert not is_stale(old_itunes)  # Apple's keep serving for months
