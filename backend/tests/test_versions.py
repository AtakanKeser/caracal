"""caracal.versions: which version a recording is, and when each version of a song first came out."""

from __future__ import annotations

from caracal.versions import Facts, rg_bit, split_group, version_of, work_bit, year


def test_the_comment_names_the_version():
    cases = {
        "live, 1991-05-17: Moore Theatre, Seattle, WA, USA": "live",
        "live acoustic": "live",
        "demo": "demo",
        "radio edit": "edit",
        "single version": "edit",
        "acoustic": "acoustic",
        "MTV Unplugged": "acoustic",
        "instrumental": "instrumental",
        "instrumental version": "instrumental",
        "karaoke version": "karaoke",
        "extended mix": "remix",
        "Skrillex remix": "remix",
        "re-recorded": "re-recording",
        "excerpt": "partial",
        "original mix": "original",
        "2011 remaster": "original",
        "mono": "original",
        "explicit": "original",
    }
    assert {c: version_of(c) for c in cases} == cases


def test_without_a_word_in_the_comment_the_work_link_then_the_release_groups_decide():
    assert version_of("", work_bit("live")) == "live"
    assert version_of("", work_bit("live"), rg_bit("live") | rg_bit("live", on=False)) == "live"
    # the attribute on a recording no live release carries is not believed ("Taper Jean Girl")
    assert version_of("", work_bit("live"), rg_bit("live", on=False) | rg_bit("compilation")) == "original"
    assert version_of("", work_bit("instrumental")) == "original"  # only on the copies an editor linked
    assert version_of("", work_bit("medley")) == "partial"
    assert version_of("", work_bit("cover")) == "original"  # a cover is still the artist's own recording
    assert version_of("", 0, rg_bit("live")) == "live"  # only ever on live albums
    assert version_of("", 0, rg_bit("live") | rg_bit("live", on=False)) == "original"  # on a studio album too
    assert version_of("2011 remaster", 0, rg_bit("demo")) == "demo"


FACTS = {
    # the canonical pick is a reissue's copy of the take; the album's own copy is redirected to it
    "canon": Facts(20040000, 20040000, 20040000, releases=3, official=3, length_ms=294000),
    "album": Facts(19910827, 19910827, 19910827, releases=1, official=1, length_ms=293000),
    # a bootleg, its sleeve dated before the album: no first release
    "early-boot": Facts(first_date=19630000, releases=1, length_ms=293000),
    "boot": Facts(first_date=19910500, releases=1, comment="live, 1991-05-17: Seattle", length_ms=330000),
    "tv": Facts(19921100, 19921100, 19921100, releases=2, official=2, work_flags=work_bit("live")),
}


def test_a_group_splits_by_version_and_each_keeps_its_own_first_release():
    got = split_group("canon", ["album", "early-boot", "boot", "tv", "not-in-the-export"], FACTS)
    assert [v.version for v in got] == ["original", "live"]
    original, live = got
    assert (original.representative, original.recordings, original.first_date) == ("canon", 3, 19910827)
    assert year(original.first_date) == 1991 and original.dated_by == "album"  # not the bootleg's 1963
    assert (live.representative, live.recordings, live.first_date, live.dated_by) == ("tv", 2, 19921100, "tv")
    # a version nothing but bootlegs carry is still dated by them
    only_boot = split_group("boot", [], FACTS)[0]
    assert (only_boot.version, only_boot.first_date) == ("live", 19910500)
    assert live.length_ms == 0  # the representative's own length, not a guess from another take


def test_the_canonical_recordings_own_version_comes_first():
    assert [v.version for v in split_group("tv", ["album"], FACTS)] == ["live", "original"]
    assert split_group("missing", [], FACTS) == []


def test_a_title_s_suffix_names_its_version_and_the_group_s_with_it():
    from caracal.versions import title_version

    cases = {
        "Mujer amante (en vivo)": "live",
        "Baharı Dilkeş - Canlı Ses": "live",
        "Lágrimas e chuva (ao vivo)": "live",
        "Song (acoustic version)": "acoustic",
        "Meet Her at the Love Parade (radio edit)": "edit",
        "Live Forever": "original",
        "Canlı Canlı": "original",
        "Song (feat. Someone)": "original",
        "I Love The Life I Live (I Live The Life I Love)": "original",  # a subtitle, not a take
        "Tutti Frutti - Live At Wembley Stadium / July 1986": "live",
        "Song (live, 1991-05-17: Seattle)": "live",
        "Back To Sleep REMIX": "remix",
        "Remix to Ignition": "original",
        "Olsun (Akustik)": "acoustic",
        "Keine Liebe (Akustikversion)": "acoustic",
        "Garota de Ipanema (Acústico)": "acoustic",
        "Love Story (Taylor’s Version)": "re-recording",
        "All Too Well (10 Minute Version) (Taylor's Version) (From The Vault)": "re-recording",
    }
    assert {t: title_version(t) for t in cases} == cases
    # every recording folded under a live title is live, whatever its own comment left unsaid
    got = split_group("album", ["canon"], FACTS, title="Song (en vivo)")
    assert [v.version for v in got] == ["live"] and got[0].recordings == 2
