from caracal.youtube import VideoCandidate, VideoService, _iso8601_seconds, clean_name, pick_best, search_query


def test_pick_best_prefers_official_audio_with_matching_length(catalog):
    track = catalog.get("t000")
    cands = [
        VideoCandidate("a", f"{track.name} karaoke version", 200, "Karaoke"),
        VideoCandidate(
            "b",
            f"{track.primary_artist} - {track.name} (Official Audio)",
            int(track.duration_ms / 1000),
            f"{track.primary_artist} - Topic",
        ),
        VideoCandidate("c", f"{track.name} 1 hour loop", 3600, "Loops"),
        VideoCandidate("d", "totally unrelated video", 30, "Someone"),
    ]
    assert pick_best(track, cands, set()).video_id == "b"
    # with the official upload excluded nothing else is convincing enough: better no video than the wrong one
    assert pick_best(track, cands, {"b"}) is None
    assert pick_best(track, [], set()) is None


def test_wrong_song_and_shorts_are_rejected(catalog):
    track = catalog.get("t000")
    other = VideoCandidate("x", "Radiohead - Creep (Official Video)", int(track.duration_ms / 1000), "Radiohead")
    short = VideoCandidate("s", f"{track.primary_artist} - {track.name} #shorts", 30, track.primary_artist)
    live = VideoCandidate(
        "l", f"{track.primary_artist} - {track.name} (Official Audio)", int(track.duration_ms / 1000), "Q", live=True
    )
    assert pick_best(track, [other, short, live], set()) is None


def test_clean_name_strips_release_suffixes():
    assert clean_name("Bohemian Rhapsody - Remastered 2011") == "Bohemian Rhapsody"
    assert clean_name("Bohemian Rhapsody (Live)") == "Bohemian Rhapsody"
    assert clean_name("Everybody's Talkin' - From \"Midnight Cowboy\"") == "Everybody's Talkin'"
    assert clean_name("Kapitel 28 - Die Zauberlimonade") == "Kapitel 28 - Die Zauberlimonade"
    assert clean_name("Gülümse") == "Gülümse"


def test_resolver_skips_non_embeddable_picks(catalog, tmp_path):
    from caracal import db as db_mod
    from caracal.config import get_settings

    class Checker:
        def __init__(self):
            self.seen = []

        def embeddable(self, video_id):
            self.seen.append(video_id)
            return not video_id.endswith("_ok")  # the best candidate is refused, the next one is fine

    class Resolver:
        name = "fake"

        def search(self, query, limit=5):
            artist = query.split(" - ")[0]
            return [
                VideoCandidate("v_ok", f"{query} (Official Audio)", 200, f"{artist} - Topic"),
                VideoCandidate("v_lyrics", f"{query} (Lyrics)", 200, "LyricsChannel"),
            ]

    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'yt.sqlite3'}")
    checker = Checker()
    svc = VideoService(get_settings(), resolvers=[Resolver()], checker=checker)
    track = catalog.get("t000")
    with db_mod._SessionLocal() as session:
        link = svc.resolve(track, session)
        assert link is not None and link.video_id == "v_lyrics"
        assert checker.seen == ["v_ok", "v_lyrics"]
        assert link.bad_video_ids == ["v_ok"]


def test_search_query_and_iso_duration(catalog):
    assert search_query(catalog.get("t000")) == "Queen - Queen anthem"
    assert _iso8601_seconds("PT3M45S") == 225
    assert _iso8601_seconds("PT1H2M") == 3720
    assert _iso8601_seconds("garbage") == 0


# ----------------------------------------------------------------------------- one back-end, no stand-in


def _service(resolvers, tmp_path, name="yt.sqlite3"):
    from caracal import db as db_mod
    from caracal.config import get_settings

    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / name}")
    return VideoService(get_settings(), resolvers=resolvers, checker=None), db_mod


class _Api:
    """Stands in for the Data API: one convincing candidate per song, and a count of what it was asked."""

    name = "data_api"

    def __init__(self, fail: Exception | None = None):
        self.calls = 0
        self.fail = fail

    def search(self, query, limit=5):
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        artist = query.split(" - ")[0]
        return [VideoCandidate("v_api", f"{query} (Official Audio)", 200, f"{artist} - Topic")]


def test_a_spent_quota_never_marks_a_song_unavailable(catalog, tmp_path):
    """The scraper used to take over here. Nothing does now, and the song is not written down as
    having no video either: that would hide it for a week over a quota that comes back tomorrow."""
    from caracal.db import VideoLink
    from caracal.youtube import QuotaExceeded

    api = _Api(fail=QuotaExceeded("quota"))
    svc, db_mod = _service([api], tmp_path)
    with db_mod._SessionLocal() as session:
        assert svc.resolve(catalog.get("t000"), session) is None
        assert session.get(VideoLink, "t000") is None  # nothing learned, nothing written
        assert svc.resolve(catalog.get("t001"), session) is None
    assert api.calls == 1  # the second song did not spend a request on a quota already known to be gone

    api.fail = None
    svc._quota_until = None  # the quota day turns over
    with db_mod._SessionLocal() as session:
        assert svc.resolve(catalog.get("t000"), session).video_id == "v_api"


def test_a_dropped_connection_is_not_a_missing_video(catalog, tmp_path):
    from caracal.db import VideoLink

    svc, db_mod = _service([_Api(fail=RuntimeError("connection reset"))], tmp_path)
    with db_mod._SessionLocal() as session:
        assert svc.resolve(catalog.get("t000"), session) is None
        assert session.get(VideoLink, "t000") is None


def test_the_quota_comes_back_at_midnight_pacific():
    from datetime import UTC, datetime

    from caracal.youtube import next_quota_day

    # 17 Sep 2026 20:00 UTC is 13:00 PDT, so the quota returns at 18 Sep 00:00 PDT = 07:00 UTC
    back = next_quota_day(datetime(2026, 9, 17, 20, 0, tzinfo=UTC))
    assert back.astimezone(UTC) == datetime(2026, 9, 18, 7, 0, tzinfo=UTC)


def test_rows_the_scraper_wrote_are_never_served(catalog, tmp_path):
    """601 rows in the real table came from yt-dlp and 31 older ones carry no source. They wait for
    the purge, and until then they must not reach a player or stand in for a search."""
    from caracal.db import VideoLink, utcnow

    api = _Api()
    svc, db_mod = _service([api], tmp_path)
    with db_mod._SessionLocal() as session:
        for tid, source in (("t000", "ytdlp"), ("t001", None)):
            session.add(
                VideoLink(
                    track_id=tid,
                    video_id="scraped",
                    title="scraped title",
                    duration_s=999,
                    source=source,
                    resolved_at=utcnow(),
                    bad_video_ids=[],
                )
            )
        session.commit()
        for tid in ("t000", "t001"):
            link = svc.resolve(catalog.get(tid), session)
            assert (link.video_id, link.source, link.duration_s) == ("v_api", "data_api", 200)
            assert "scraped" not in (link.title or "")
    assert api.calls == 2  # the cached rows were not a reason to skip the search

    # with no back-end configured the rows are simply not there, and they are left as they were
    off, db_mod = _service([], tmp_path, name="off.sqlite3")
    with db_mod._SessionLocal() as session:
        session.add(VideoLink(track_id="t002", video_id="scraped", source="ytdlp", resolved_at=utcnow(), bad_video_ids=[]))
        session.commit()
        assert off.resolve(catalog.get("t002"), session) is None
        assert session.get(VideoLink, "t002").video_id == "scraped"


def test_a_song_the_api_cannot_find_keeps_nothing_of_the_scrapers(catalog, tmp_path):
    from caracal.db import VideoLink, utcnow

    class Nothing(_Api):
        def search(self, query, limit=5):
            self.calls += 1
            return []

    svc, db_mod = _service([Nothing()], tmp_path)
    with db_mod._SessionLocal() as session:
        session.add(
            VideoLink(
                track_id="t000",
                video_id="scraped",
                title="scraped title",
                duration_s=999,
                source="ytdlp",
                resolved_at=utcnow(),
                bad_video_ids=[],
            )
        )
        session.commit()
        assert svc.resolve(catalog.get("t000"), session) is None
        row = session.get(VideoLink, "t000")
        assert (row.video_id, row.title, row.duration_s, row.source, row.unavailable) == (None, None, None, "data_api", True)


def test_without_a_key_youtube_mode_is_off_and_says_so(app_client, monkeypatch):
    from caracal import youtube as yt
    from caracal.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "youtube_api_key", None)
    svc = VideoService(settings, checker=None)
    assert svc.resolvers == [] and not svc.available and svc.active == "off"

    assert app_client.get("/music/config").json()["youtube"] is True  # the fixture has a back-end
    yt.set_video_service(svc)
    assert app_client.get("/music/config").json()["youtube"] is False
    tid = app_client.get("/catalog/search", params={"q": "queen"}).json()[0]["id"]
    assert app_client.get(f"/catalog/tracks/{tid}/video").status_code == 404


# ----------------------------------------------------------------------------- videos already known


class _ApiWithKnown(_Api):
    """The Data API with videos.list: `playable` are the known videos that pass its status checks."""

    def __init__(self, playable):
        super().__init__()
        self.playable, self.checked = playable, []

    def check(self, video_ids):
        self.checked.append(list(video_ids))
        return [c for c in self.playable if c.video_id in video_ids]


def test_a_known_video_is_checked_and_played_without_a_search(catalog, tmp_path):
    track = catalog.get("t000")
    official = VideoCandidate("known_ok", f"{track.primary_artist} - {track.name} (Official Video)", 200, track.primary_artist)
    api = _ApiWithKnown([official])
    svc, db_mod = _service([api], tmp_path)
    with db_mod._SessionLocal() as session:
        link = svc.resolve(track, session, known=["known_kids", "known_ok"])
        assert link.video_id == "known_ok" and link.source == "data_api"
        assert link.bad_video_ids == ["known_kids"]  # the status check turned it away: not offered again
    assert api.checked == [["known_kids", "known_ok"]] and api.calls == 0  # one unit, no hundred-unit search


def test_known_videos_that_do_not_pass_leave_it_to_the_search(catalog, tmp_path):
    track = catalog.get("t000")
    wrong = VideoCandidate("known_wrong", "Radiohead - Creep (Official Video)", 200, "Radiohead")
    api = _ApiWithKnown([wrong])
    svc, db_mod = _service([api], tmp_path)
    with db_mod._SessionLocal() as session:
        assert svc.resolve(track, session, known=["known_wrong"]).video_id == "v_api"
    assert api.calls == 1


def test_videos_list_keeps_only_public_embeddable_videos_not_made_for_kids():
    import httpx

    from caracal.youtube import DataApiResolver

    def video(vid, privacy="public", embeddable=True, kids=False):
        return {
            "id": vid,
            "snippet": {"title": f"Song {vid}", "channelTitle": "Artist", "liveBroadcastContent": "none"},
            "status": {"privacyStatus": privacy, "embeddable": embeddable, "madeForKids": kids},
            "contentDetails": {"duration": "PT3M20S"},
        }

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/videos") and request.url.params["part"] == "snippet,status,contentDetails"
        items = [video("ok"), video("kids", kids=True), video("private", privacy="private"), video("noembed", embeddable=False)]
        return httpx.Response(200, json={"items": items})

    resolver = DataApiResolver("key")
    resolver.http = httpx.Client(base_url="https://www.googleapis.com/youtube/v3", transport=httpx.MockTransport(handle))
    got = resolver.check(["ok", "kids", "private", "noembed"])
    assert [(c.video_id, c.duration_s) for c in got] == [("ok", 200)]
