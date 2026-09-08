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
