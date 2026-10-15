"""Which version of a song a MusicBrainz recording is, and when each version was first released.

The canonical dump keeps one recording per artist credit and title and redirects the others to it
(canonical_recording_redirect): on 2026-09-17, 7.9 million recordings pointed to 3.6 million. Most
are the same take on another release, but not all: Pearl Jam's "Even Flow" gathers 853 recordings,
nearly all of them live, and a live and a studio version stay two records (docs/roadmap.md,
"Versions are separate records"). So a group is split by version before anything is taken from it:
one record per version the group holds, dated by the earliest release among that version's
recordings. The earliest is what a song's year means, and the canonical recording alone often
misses it: it can be a later reissue's copy of the same take.

A recording's version is read, the most explicit source first, from
  its disambiguation comment     "live, 1991-05-17: ...", "demo", "radio edit", "acoustic"
  its recording-of-work link     the live attribute, where the recording is on a live release (or
                                 its releases are unknown), and the partial or medley attribute
  the release groups it is on    only ever on live albums, or only on demos, remixes or DJ mixes
and is "original" otherwise. A comment that names no version ("2011 remaster", "mono", "explicit")
leaves the question to the other two. The link's instrumental and karaoke attributes are not used:
they sit on whichever copies of a take an editor linked to its work, so a jazz standard's one take
would split into an instrumental and an original by which copy was linked (Wes Montgomery's "The
Shadow of Your Smile", 1965, then dated 1987); the comment still names an instrumental version.

A version is dated by the earliest release of any of its recordings, bootlegs aside: many early
releases carry no status, and preferring official ones dated takes decades late, while a bootleg is
dated as its sleeve says ("Newport Complete, 1963-1965" put "Like a Rolling Stone" in 1963). Only a
version nothing but bootlegs carry is dated by one.

Dates are integers yyyymmdd with 00 for an unknown month or day, so 1991 alone is 19910000 and sorts
before any day of that year: the earliest date is never stated more precisely than it is known.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

VERSIONS = (
    "original",
    "live",
    "demo",
    "remix",
    "edit",
    "acoustic",
    "instrumental",
    "karaoke",
    "re-recording",
    "partial",
    "dj-mix",
)

# Release-group secondary types, as MusicBrainz names them lowercased. A recording's rg_flags hold two
# bits per type: it appears on a release group of that type, and it appears on one without it.
RG_TYPES = ("live", "demo", "remix", "dj-mix", "compilation", "soundtrack")
# Attributes of a recording-of-work link that say something about the recording.
WORK_ATTRS = ("live", "partial", "instrumental", "cover", "medley", "karaoke")


def rg_bit(kind: str, on: bool = True) -> int:
    """The rg_flags bit for appearing on (or off) a release group of this secondary type."""
    return 1 << (2 * RG_TYPES.index(kind) + (0 if on else 1))


def work_bit(attr: str) -> int:
    return 1 << WORK_ATTRS.index(attr)


def only_on(rg_flags: int, kind: str) -> bool:
    """Every release the recording appears on is of this kind."""
    return bool(rg_flags & rg_bit(kind)) and not rg_flags & rg_bit(kind, on=False)


# the first that matches decides; the order puts a version's own name before what it may contain
# ("live acoustic" is live, "demo edit" a demo)
_COMMENT = (
    # "live" in the languages titles use most; MusicBrainz's own comments say "live"
    ("live", re.compile(r"\b(?:live|en vivo|ao vivo|al vivo|dal vivo|en directo|directo|canl[ıi]|ライブ|라이브)\b")),
    ("demo", re.compile(r"\bdemo\b")),
    ("karaoke", re.compile(r"\bkaraoke\b")),
    ("instrumental", re.compile(r"\binstrumental\b")),
    ("acoustic", re.compile(r"\b(?:acoustic|acoustique|ac[úu]stic[oa]s?|unplugged)\b|\bakustik")),
    # Taylor Swift's re-recordings name themselves in their titles, and nowhere else
    ("re-recording", re.compile(r"\bre-?record|\btaylor['’]s version\b")),
    ("edit", re.compile(r"\bedit\b|\b(?:radio|single) (?:version|mix)\b")),
    ("remix", re.compile(r"\bre-?mix|\brmx\b|\b(?:extended|club|dub|dance|12-inch|12\") (?:mix|version)\b")),
    ("partial", re.compile(r"\b(?:excerpt|medley|snippet|partial)\b")),
)


_SUFFIXES = re.compile(r"\s[-–]\s.*$|[(\[][^)\]]*[)\]]")
# in a title the English word is a take only where it reads as one ("(Live)", "- Live at Wembley",
# "(live version)"); "(I Live the Life I Love)" is a subtitle
_LIVE_MARKER = re.compile(
    r"^\W*live\b|\blive\s+(?:at|in|from|on|version|session|recording|performance)\b|\blive\W*$", re.IGNORECASE
)
_ENGLISH_LIVE_ONLY = re.compile(r"\blive\b", re.IGNORECASE)
_TRAILING_REMIX = re.compile(r"\bre-?mix\s*$", re.IGNORECASE)


def title_version(title: str) -> str:
    """The version a title's suffix names ("Mujer amante (en vivo)", "Baharı Dilkeş - Canlı Ses",
    "Song (acoustic version)"), read as a comment would be; "original" when it names none. Only the
    suffix is read, and a title ending in "remix": "Live Forever" and "Canlı Canlı" name no version."""
    for part in _SUFFIXES.findall(title):
        found = version_of(part)
        english = found == "live" and _ENGLISH_LIVE_ONLY.search(part) and version_of(_ENGLISH_LIVE_ONLY.sub("", part)) != "live"
        if english and not _LIVE_MARKER.search(part.strip(" -–()[]")):
            continue
        if found != "original":
            return found
    stem = _SUFFIXES.sub("", title)
    return "remix" if _TRAILING_REMIX.search(stem) else "original"


def version_of(comment: str = "", work_flags: int = 0, rg_flags: int = 0) -> str:
    """The version a recording is, from its disambiguation comment, its work-link attributes and the
    release groups it appears on (see the module docstring)."""
    text = comment.lower()
    for name, pattern in _COMMENT:
        if pattern.search(text):
            return name
    # a work link's live attribute is believed where the recording is on a live release, or where
    # nothing is known of its releases: Kings of Leon's "Taper Jean Girl", on twenty studio and
    # compilation releases and no live one, carries it too
    if work_flags & work_bit("live") and (rg_flags & rg_bit("live") or not rg_flags):
        return "live"
    if work_flags & (work_bit("partial") | work_bit("medley")):
        return "partial"
    for kind in ("live", "demo", "remix", "dj-mix"):
        if only_on(rg_flags, kind):
            return kind
    return "original"


@dataclass(frozen=True, slots=True)
class Facts:
    """What the full MusicBrainz export says about one recording (scripts/extract_mb_recordings.py)."""

    first_date: int = 0  # earliest release, any status
    first_release: int = 0  # earliest release that is not a bootleg (nor cancelled or expunged)
    first_official: int = 0  # earliest official release
    releases: int = 0  # release tracks it appears on
    official: int = 0
    rg_flags: int = 0
    work_flags: int = 0
    length_ms: int = 0
    comment: str = ""
    language: str = ""  # the language most of its releases' tracklists are in (ISO 639-3)
    language_share: int = 0  # percent of its releases with a language that say that one

    @property
    def version(self) -> str:
        return version_of(self.comment, self.work_flags, self.rg_flags)


@dataclass(frozen=True, slots=True)
class Version:
    """One version of one song: the recordings of a canonical group that share it."""

    canonical: str  # the group's canonical recording
    version: str
    representative: str  # the recording that stands for this version
    recordings: int
    first_date: int  # the earliest release of any of them, bootlegs only where nothing else is dated
    dated_by: str  # the recording that release carries
    first_official: int  # the earliest official release of any of them
    length_ms: int  # the representative's
    lengths_ms: tuple[int, ...] = ()  # every length its recordings have, ascending

    def as_long_as(self, length_ms: int, tolerance_ms: int = 7000) -> bool | None:
        """Is one of its recordings this long, within the tolerance? None when either side has no length."""
        if length_ms <= 0 or not self.lengths_ms:
            return None
        return any(abs(x - length_ms) <= tolerance_ms for x in self.lengths_ms)


def earliest(dates: Iterable[int]) -> int:
    known = [d for d in dates if d]
    return min(known) if known else 0


def split_group(canonical: str, members: Iterable[str], facts: Mapping[str, Facts], title: str = "") -> list[Version]:
    """A canonical group split by version, the canonical recording's own version first.

    `members` are the recordings redirected to `canonical`; recordings missing from `facts` are left
    out. Within a version the canonical recording stands for it when it belongs there, otherwise the
    one on the most official releases, then the earliest. Every recording of a group carries its
    title, so a `title` that names a version ("(en vivo)") makes that version of every recording
    nothing else gave one."""
    named = title_version(title)
    by_version: dict[str, list[str]] = {}
    for mbid in (canonical, *members):
        f = facts.get(mbid)
        if f is not None:
            version = named if f.version == "original" else f.version
            by_version.setdefault(version, []).append(mbid)
    out = []
    for version, mbids in by_version.items():
        rep = (
            canonical
            if canonical in mbids
            else min(mbids, key=lambda m: (-facts[m].official, facts[m].first_date or 99999999, m))
        )
        dated = [(facts[m].first_release, m) for m in mbids if facts[m].first_release] or [
            (facts[m].first_date, m) for m in mbids if facts[m].first_date
        ]
        when, first = min(dated, key=lambda x: (x[0], x[1] != rep, x[1])) if dated else (0, "")
        out.append(
            Version(
                canonical=canonical,
                version=version,
                representative=rep,
                recordings=len(mbids),
                first_date=when,
                dated_by=first,
                first_official=earliest(facts[m].first_official for m in mbids),
                length_ms=facts[rep].length_ms,
                lengths_ms=tuple(sorted({facts[m].length_ms for m in mbids} - {0})),
            )
        )
    own = facts[canonical].version if canonical in facts else ""
    return sorted(out, key=lambda v: (v.version != own, VERSIONS.index(v.version) if v.version in VERSIONS else 99))


def year(date: int) -> int:
    return date // 10000
