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


def test_a_rate_limited_store_is_never_cached_as_unavailable(catalog, tmp_path):
    """Deezer used to answer when iTunes would not. Nothing does now, and the song still must not be
    written down as having no preview over a limit that lifts in a minute."""
    from sqlalchemy import select

    from caracal import db as db_mod
    from caracal.previews import ItunesResolver, PreviewService, PreviewUnavailableNow, RateLimited

    assert [type(r) for r in PreviewService().resolvers] == [ItunesResolver]  # one store, no stand-in

    class Limited:
        name = "itunes"

        def search(self, track, country, limit=6):
            raise RateLimited("429")

    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'pv.sqlite3'}")
    with db_mod._SessionLocal() as session:
        try:
            PreviewService(resolvers=[Limited()]).resolve(catalog.get("t001"), "tr", session)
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


def _deezer_row(tid: str):
    from caracal.db import PreviewLink, utcnow

    return PreviewLink(
        track_id=tid,
        country="tr",
        provider="deezer",
        preview_url="https://cdn.deezer.com/clip.mp3",
        artwork_url="https://cdn.deezer.com/cover.jpg",
        link_url="https://deezer.com/track/77",
        title="from deezer",
        duration_s=30,
        resolved_at=utcnow(),
        unavailable=False,
    )


def test_rows_deezer_left_are_never_served(catalog, tmp_path, fake_previews):
    """176,923 cached links came from Deezer, whose terms allow no commercial use. They wait for the
    purge; until then a fresh one is still not an answer, and nothing of it survives a second look."""
    from caracal import db as db_mod
    from caracal.previews import PreviewService, PreviewUnavailableNow, RateLimited

    class Nothing:
        name = "itunes"

        def search(self, track, country, limit=6):
            return []

    class Limited:
        name = "itunes"

        def search(self, track, country, limit=6):
            raise RateLimited("429")

    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'q.sqlite3'}")
    with db_mod._SessionLocal() as session:
        for tid in ("t000", "t001", "t002"):
            session.add(_deezer_row(tid))
        session.commit()

        # iTunes knows the song: its answer replaces the row whole
        link = PreviewService(resolvers=[fake_previews]).resolve(catalog.get("t000"), "tr", session)
        assert link.provider == "itunes" and "deezer" not in (link.preview_url + (link.artwork_url or "") + (link.link_url or ""))
        assert fake_previews.calls  # the cached row was not a reason to skip the lookup

        # iTunes does not: the row says so and keeps no cover, link or title of Deezer's
        assert PreviewService(resolvers=[Nothing()]).resolve(catalog.get("t001"), "tr", session) is None
        row = session.get(db_mod.PreviewLink, ("t001", "tr"))
        assert row.unavailable and row.provider is None
        assert (row.preview_url, row.artwork_url, row.link_url, row.title, row.duration_s) == (None, None, None, None, None)

        # iTunes cannot be asked right now: not served either, and left alone for the next try
        try:
            PreviewService(resolvers=[Limited()]).resolve(catalog.get("t002"), "tr", session)
            raise AssertionError("expected PreviewUnavailableNow")
        except PreviewUnavailableNow:
            pass
        assert session.get(db_mod.PreviewLink, ("t002", "tr")).provider == "deezer"


def test_the_clip_relay_is_gone(app_client):
    """A preview is "streamed only, and not downloaded, saved, cached": this server never carries one."""
    tid = app_client.get("/catalog/search", params={"q": "queen"}).json()[0]["id"]
    assert app_client.get(f"/catalog/tracks/{tid}/clip").status_code == 404
    body = app_client.get(f"/catalog/tracks/{tid}/preview", params={"country": "tr"}).json()
    assert body["preview_url"] == "https://audio/preview.m4a"  # the store's own URL, handed out as it is


class _Store:
    """iTunes with a lookup by id: `songs` maps an Apple id to what the store answers for it."""

    name = "itunes"

    def __init__(self, songs):
        self.songs, self.searches, self.lookups = songs, 0, []

    def lookup(self, song_id, country):
        self.lookups.append((song_id, country))
        return [self.songs[song_id]] if song_id in self.songs else []

    def search(self, track, country, limit=6):
        self.searches += 1
        dur = int(track.duration_ms / 1000)
        return [PreviewCandidate("itunes", 77, track.name, track.primary_artist, dur, "p-search", None, None)]


def test_a_known_apple_id_is_looked_up_instead_of_searched_for(catalog, tmp_path):
    from caracal import db as db_mod
    from caracal.previews import PreviewService

    track = catalog.get("t001")
    dur = int(track.duration_ms / 1000)
    store = _Store({555: PreviewCandidate("itunes", 555, track.name, track.primary_artist, dur, "p-known", "art", "url")})
    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'pv.sqlite3'}")
    with db_mod._SessionLocal() as session:
        link = PreviewService(resolvers=[store]).resolve(track, "tr", session, known=555)
        assert (link.apple_track_id, link.preview_url) == (555, "p-known")
    assert store.lookups == [(555, "tr")] and store.searches == 0


def test_a_known_id_for_another_song_falls_back_to_the_search(catalog, tmp_path):
    from caracal import db as db_mod
    from caracal.previews import PreviewService

    track = catalog.get("t001")
    store = _Store({555: PreviewCandidate("itunes", 555, "Creep", "Radiohead", 238, "p-wrong", None, None)})
    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'pv2.sqlite3'}")
    with db_mod._SessionLocal() as session:
        link = PreviewService(resolvers=[store]).resolve(track, "us", session, known=555)
        assert link.preview_url == "p-search"
    assert store.searches == 1
