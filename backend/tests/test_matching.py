"""caracal.matching: catalog songs to MusicBrainz recordings, in stages of falling certainty."""

from __future__ import annotations

import csv
from dataclasses import replace

import pytest

from caracal.matching import (
    Song,
    choose,
    clean_title,
    credit_names,
    dropped_version,
    fold,
    fold_name,
    fold_title,
    match_candidates,
    match_recordings,
)
from caracal.versions import Version

HEADER = [
    "id",
    "artist_credit_id",
    "artist_mbids",
    "artist_credit_name",
    "release_mbid",
    "release_name",
    "recording_mbid",
    "recording_name",
    "combined_lookup",
    "score",
]
ROWS = [
    ("a-queen", "Queen", "Bohemian Rhapsody", "rec-boh", 100),
    ("a-queen", "Queen", "Bohemian Rhapsody", "rec-boh-live", 5000),  # same song, later in the ranking
    ("a-queen,a-bowie", "Queen & David Bowie", "Under Pressure", "rec-up", 200),
    ("a-sg", "Simon & Garfunkel", "Mrs. Robinson", "rec-sg", 300),
    ("a-jb,a-dc,a-gv", "Justin Bieber feat. Daniel Caesar & Giveon", "Peaches", "rec-peach", 400),
    ("a-tarkan", "Tarkan", "Şımarık", "rec-sim", 500),
    ("a-utada", "宇多田ヒカル", "First Love", "rec-fl", 600),
    ("a-stevie", "Stevie Wonder", "Superstition", "rec-sup", 700),
    ("a-bey", "Beyoncé", "Formation", "rec-form", 800),
    ("a-beatles", "The Beatles", "Come Together", "rec-come", 900),
    ("a-ac", "AC/DC", "Rock & Roll Train", "rec-rrt", 1000),
    ("a-dolly,a-jett", "Dolly Parton feat. Joan Jett & the Blackhearts", "I Hate Myself for Loving You", "rec-dolly", 50),
    ("a-jett", "Joan Jett and the Blackhearts", "I Hate Myself for Loving You", "rec-jett", 1100),
    ("a-bb,a-ec", "B.B. King & Eric Clapton", "Ten Long Years", "rec-tly", 1200),
    ("a-krov", "Кровосток", "Юрик Паршев", "rec-krov", 1300),
    ("a-queen", "Queen", "Tutti Frutti", "rec-tf", 1400),
    ("a-oasis", "Oasis", "Live Forever", "rec-lf", 1500),
    ("a-prince", "Prince", "Gett Off", "rec-go-live", 50),  # a 1992 live take, credited to Prince alone
    ("a-prince,a-npg", "Prince & The New Power Generation", "Gett Off", "rec-go-npg", 2000),  # the single
]


@pytest.fixture()
def dump(tmp_path):
    path = tmp_path / "canonical.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        for n, (ids, credit, title, rec, score) in enumerate(ROWS):
            w.writerow([n, n, ids, credit, f"rel-{rec}", "release", rec, title, "unused", score])
    return path


def test_folding_drops_marks_and_romanises_only_cyrillic():
    assert fold("Şımarık") == "simarik" and fold("İstanbul") == "istanbul"
    assert fold("Beyoncé") == "beyonce" and fold("Mötley Crüe") == "motleycrue" and fold("straße") == "strasse"
    assert fold("Sigur Rós – Hoppípolla!") == "sigurroshoppipolla"
    assert fold("宇多田ヒカル") == "宇多田ヒカル"  # not romanised: both sides are compared as written
    assert fold("Кровосток") == "krovostok" and fold("Мумий Тролль") == "mumiytroll"  # the one script spelt in Latin
    assert fold_name("Joan Jett & the Blackhearts") == fold_name("Joan Jett and the Blackhearts")
    assert fold("ＦＵＬＬ") == "full"
    assert fold_title("Rock & Roll") == fold_title("Rock and Roll")


def test_our_titles_lose_what_musicbrainz_keeps_elsewhere():
    assert clean_title("Peaches (feat. Daniel Caesar & Giveon)") == "Peaches"
    assert clean_title("Heavy Metal Thunder - 2009 Remastered Version") == "Heavy Metal Thunder"
    assert clean_title("Song - feat. X") == "Song"
    assert clean_title("Dancing with Myself") == "Dancing with Myself"


def test_a_credit_is_split_only_when_it_credits_several_artists():
    lead, every = credit_names("Queen & David Bowie", 2)
    assert {"queen", "queendavidbowie"} <= lead and "davidbowie" in every - lead
    assert credit_names("Simon & Garfunkel", 1) == (frozenset({"simongarfunkel"}),) * 2


def _match(dump, *songs):
    return match_recordings(dump, list(songs))


def test_each_stage_says_what_it_rests_on(dump):
    got = _match(
        dump,
        Song("boh", "Bohemian Rhapsody - Remastered 2011", "Queen"),
        Song("up-all", "Under Pressure", "Queen", ("Queen", "David Bowie")),
        Song("up-first", "Under Pressure", "Queen"),
        Song("peach", "Peaches (feat. Daniel Caesar & Giveon)", "Justin Bieber", ("Justin Bieber", "Daniel Caesar", "Giveon")),
        Song("sim", "Şımarık", "Tarkan"),
        Song("fl", "First Love", "宇多田ヒカル"),
        Song("bey", "Formation", "Beyonce"),
        Song("rrt", "Rock and Roll Train", "AC/DC"),
        Song("typo", "Come Togather", "The Beatles"),
        Song("krov", "Юрик Паршев", "Krovostok"),
    )
    assert (got["boh"].recording_mbid, got["boh"].stage) == ("rec-boh", "exact")  # the canonical one, not the live one
    assert got["up-all"].stage == "exact"  # all our artists together are the credit
    assert (got["up-first"].recording_mbid, got["up-first"].stage) == ("rec-up", "credit")
    assert got["up-first"].artist_mbids == ("a-queen", "a-bowie")
    assert got["peach"].stage == "exact"
    assert {got[k].stage for k in ("sim", "fl", "bey", "rrt", "krov")} == {"exact"}
    typo = got["typo"]
    assert (typo.recording_mbid, typo.stage, typo.certain) == ("rec-come", "fuzzy", False) and typo.similarity >= 90
    assert all(m.certain for k, m in got.items() if k != "typo")


def test_no_match_rather_than_the_wrong_one(dump):
    got = _match(
        dump,
        Song("utada-romaji", "First Love", "Utada Hikaru"),  # romaji against kanji: a known limit, not a guess
        Song("eve", "Superstition", "Eve"),  # a short name inside a longer one is not that artist
        Song("simon", "Mrs. Robinson", "Simon"),  # nor is one half of a duo's name
        Song("nobody", "Unknown Song", "Nobody"),
    )
    assert got == {}


def test_a_guest_spot_is_offered_for_review_only(dump):
    got = _match(
        dump,
        Song("jett", "I Hate Myself for Loving You", "Joan Jett & The Blackhearts"),
        Song("clapton", "Ten Long Years", "Eric Clapton"),
    )
    # the band's own recording, though the dump ranks Dolly Parton's cover with them as a guest first
    assert (got["jett"].recording_mbid, got["jett"].stage) == ("rec-jett", "exact")
    # Clapton is the second name on a duet: perhaps his song, perhaps not, so a person decides
    clapton = got["clapton"]
    assert (clapton.recording_mbid, clapton.stage, clapton.certain) == ("rec-tly", "guest", False)


def test_a_live_take_is_found_but_not_confirmed(dump):
    assert dropped_version("Tutti Frutti - Live At Wembley Stadium / July 1986", "Tutti Frutti") == "live"
    assert dropped_version("Song - Radio Edit", "Song") == "edit"
    assert dropped_version("Live Forever - Remastered", "Live Forever") == ""
    # a live take named in another language is kept by cleaning and read from the suffix
    for title in ("La Niña Que Llora en Tus Fiestas - Directo Mexico", "Por Quê? - Ao Vivo", "Gel (Canlı)", "Ojalá (En Vivo)"):
        assert dropped_version(title, title) == "live", title
    assert dropped_version("Canlı Canlı", "Canlı Canlı") == ""  # in the title itself, not a suffix
    assert dropped_version("Song (Acoustic)", "Song (Acoustic)") == "acoustic"
    # cleaning dropped "- Single Version", and what it drops names no other take
    assert dropped_version("Superstition - Single Version", "Superstition") == ""


def test_a_candidate_whose_own_title_names_the_take_has_that_version(dump):
    (canon,) = match_candidates(dump, [Song("tf", "Tutti Frutti - Live At Wembley Stadium", "Queen")])["tf"]
    titled = replace(canon, mb_title="Tutti Frutti (en vivo)")  # nothing in the facts says live; the title does
    got = choose([titled], {"rec-tf": [_version("rec-tf", "original", "rec-tf", 204000)]}, 204240)
    assert (got.record_version, got.certain) == ("live", True)
    got = _match(
        dump,
        Song("tf", "Tutti Frutti - Live At Wembley Stadium / July 1986", "Queen"),
        Song("lf", "Live Forever - Remastered", "Oasis"),
    )
    # the dump calls the live take and the studio one by the same name, so only a person can choose
    tf = got["tf"]
    assert (tf.recording_mbid, tf.stage, tf.version, tf.certain) == ("rec-tf", "exact", "live", False)
    assert (got["lf"].version, got["lf"].certain) == ("", True)


def _version(canonical, version, representative, *lengths):
    return Version(canonical, version, representative, len(lengths), 0, "", 0, lengths[0] if lengths else 0, tuple(lengths))


def test_length_and_version_choose_among_the_candidates(dump):
    found = match_candidates(dump, [Song("go", "Gett Off", "Prince", length_ms=273000)])["go"]
    assert [(m.recording_mbid, m.stage) for m in found] == [("rec-go-live", "exact"), ("rec-go-npg", "credit")]
    groups = {
        "rec-go-live": [_version("rec-go-live", "live", "rec-go-live", 372000, 404000, 278000)],
        "rec-go-npg": [_version("rec-go-npg", "original", "rec-go-npg", 272600)],
    }
    got = choose(found, groups, 273000)
    # the single's group holds the original, as long as ours; the live group holds none, whatever its lengths
    assert (got.recording_mbid, got.record_version, got.length_ok, got.certain) == ("rec-go-npg", "original", True, True)
    # names alone would take the exact stage, and could not say it was a live take
    assert choose(found, {}, 273000).recording_mbid == "rec-go-live" and choose(found, {}, 273000).certain


def test_a_song_is_given_the_version_its_title_names(dump):
    (live_canon,) = match_candidates(dump, [Song("tf", "Tutti Frutti - Live At Wembley Stadium", "Queen")])["tf"]
    with_live = {"rec-tf": [_version("rec-tf", "original", "rec-tf", 150000), _version("rec-tf", "live", "rec-tf-1986", 204000)]}
    got = choose([live_canon], with_live, 204240)
    assert (got.record_version, got.representative, got.length_ok, got.certain) == ("live", "rec-tf-1986", True, True)
    studio_only = {"rec-tf": [_version("rec-tf", "original", "rec-tf", 150000)]}
    got = choose([live_canon], studio_only, 204240)
    assert (got.record_version, got.certain) == ("original", False)  # another take: a person decides
    boh = match_candidates(dump, [Song("boh", "Bohemian Rhapsody", "Queen")])["boh"]
    live_only = {"rec-boh": [_version("rec-boh", "live", "rec-boh", 400000)]}
    got = choose(boh, live_only, 354000)
    assert (got.recording_mbid, got.record_version, got.certain) == ("rec-boh", "live", False)  # nothing but a live take


def test_with_nothing_certain_review_sees_the_candidate_that_fits(dump):
    found = match_candidates(dump, [Song("go", "Gett Off", "Prince", length_ms=273000)])["go"]
    live_only, fuzzy_original = found[0], replace(found[1], stage="fuzzy", similarity=94.0)
    groups = {
        "rec-go-live": [_version("rec-go-live", "live", "rec-go-live", 372000)],
        "rec-go-npg": [_version("rec-go-npg", "original", "rec-go-npg", 272600)],
    }
    got = choose([live_only, fuzzy_original], groups, 273000)
    assert (got.recording_mbid, got.stage, got.certain) == ("rec-go-npg", "fuzzy", False)
