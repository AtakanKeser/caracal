"""Match catalog songs to MusicBrainz recordings.

The catalog is being rebuilt from MusicBrainz (docs/roadmap.md), so every row of the new one carries
a recording MBID by construction. What needs matching is the old one: a listener's plays, likes and
skips are keyed by today's track ids, and they move to the rebuilt catalog only for the songs that
find their recording. On 2026-09-18 an exact key alone found one for 62.3 % of a stratified sample.

Matching runs in four stages of falling certainty, and every match says which stage made it:

  exact   the artist (our first one, or all of ours together) and the title fold to the same keys
          as a MusicBrainz credit and recording
  credit  the title folds the same and the credit leads with our first artist, so "Under
          Pressure" by Queen finds the recording credited to "Queen & David Bowie"
  guest   the title folds the same and our first artist is credited, but not first: a duet, a
          feature, or someone else's cover featuring them
  fuzzy   the credit or the title is only near ours: a misspelt name, a typo in a title

An uncertain match is never approved automatically (docs/roadmap.md): `exact` and `credit` may be,
`guest` and `fuzzy` go to review.

Version suffixes are dropped from our titles before comparing ("- 2011 Remaster", "- Live at
Wembley Stadium"), because the dump's recording titles rarely carry one. Most name another release
of the same recording. "Live", "demo", "re-recorded" and "edit" name another recording, which the
dump cannot tell from the studio one by its name: such a match keeps its stage and says which take
its title named. A live take named in another language ("- Ao Vivo", "(En Vivo)", "- Canlı") is
not dropped, as both sides usually carry it, but it is read the same way. By names alone, on
2026-10-14, such matches agreed in length with the recording they found 54 % of the time (87
checked), against 94 % for the other exact matches, so the take is looked for in the candidate's
group (below).

The scan keeps a song's best few candidates, best first by stage and then by the dump's own score
(it ranks a song's recordings so the canonical release comes first). `choose` then reads each
candidate's group, the recordings the dump folded into it split by version (caracal.versions), and
weighs artist, title, length and version together (docs/roadmap.md). Within exact and credit, a
candidate whose group holds the version our title names, with a recording of it as long as ours
(±7 s), comes first, then one whose group holds that version at all, and only then does the stage
decide. On 2026-10-14 "Gett Off" by Prince found a 1992 live take credited to Prince at the exact
stage, while the single, credited to Prince & The New Power Generation, waited at the credit stage.
When no candidate can be certain, the one that fits best goes to review, whatever stage found it:
Pearl Jam's "Faithful" names a live-only group exactly, and the studio take, spelt "Faithfull" on
the album, only fuzzily.

With the groups read, a match is certain when its names are (exact or credit) and its group holds
the version the title names: a plain title whose group holds only live takes goes to review, and a
"- Live" title is certain once its group has a live version. Without the groups only the names are
known, and a title that names a take goes to review.

Folding is applied to both sides and is ours: lowercase, compatibility decomposition, accents
dropped, the letters that do not decompose mapped by hand (Turkish dotless i, ø, ł, æ, ß and a
few more), Cyrillic spelt in Latin letters, and every character that is not a letter or a digit in
some script removed. No other script is romanised. The dump's own combined_lookup column is built
with unidecode, which is GPL-2.0 and reads kanji as Chinese (宇多田ヒカル becomes
"yuduotianhikaru"), so it is not used: Japanese is compared as Japanese, which finds the recording
where both sides wrote the name the same way and misses it where one side wrote romaji, as
unidecode does too.
"""

from __future__ import annotations

import csv
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

from caracal.versions import VERSIONS, Version, title_version
from caracal.youtube import clean_name

STAGES = ("exact", "credit", "guest", "fuzzy")
_CLASS = {"exact": 0, "credit": 0, "guest": 1, "fuzzy": 2}  # stages weighed together; only class 0 can be certain
PER_SONG = 8  # candidates the scan keeps for each song
LENGTH_TOLERANCE_MS = 7000
# the take a title names (dropped_version), as caracal.versions names that version
TAKES = {"live": "live", "demo": "demo", "edit": "edit", "re-recorded": "re-recording", "rerecorded": "re-recording"}
TAKES |= {v: v for v in VERSIONS if v != "original"}  # a version named in a suffix keeps its own name
FUZZY_ARTIST = 92  # rapidfuzz ratio on folded keys
FUZZY_TITLE = 90
MIN_FUZZY_LEN = 5  # shorter keys are near too many others to mean anything

# Cyrillic is romanised, on both sides, because the two sides disagree on script for the same artist:
# the catalog writes "Krovostok" where MusicBrainz writes "Кровосток". The letters follow BGN/PCGN,
# simplified (е and ё are always e), so a name spelt by another scheme ("Vysotsky" for Высоцкий,
# "vysotskiy" here) still misses. Mapped before decomposition, so й and ё are read as letters of
# their own and not as и and е with a mark.
_CYRILLIC = {
    "а": "a", "б": "b", "в": "v", "г": "g", "ґ": "g", "д": "d", "ђ": "dj", "е": "e", "ё": "e", "є": "ye",
    "ж": "zh", "з": "z", "и": "i", "і": "i", "ї": "yi", "й": "y", "ј": "j", "к": "k", "л": "l", "љ": "lj",
    "м": "m", "н": "n", "њ": "nj", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "ћ": "c", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "џ": "dz", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y",
    "ь": "", "э": "e", "ю": "yu", "я": "ya",
}  # fmt: skip
_LETTERS = str.maketrans(
    {"ı": "i", "ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe", "ß": "ss", **_CYRILLIC}
)
_NOT_WORD = re.compile(r"[\W_]+")
_AMPERSAND = re.compile(r"\s*&\s*")
_NAME_AND = re.compile(r"\s*&\s*|\s+and\s+", re.IGNORECASE)
# "(feat. X)" sits in our titles and in MusicBrainz's credits; "with" only counts inside brackets,
# where it never starts a real subtitle ("Dancing with Myself" is left alone)
_FEAT = re.compile(r"\s*[(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s[^)\]]*[)\]]", re.IGNORECASE)
_DASH_FEAT = re.compile(r"\s+[-–]\s+(?:feat\.?|ft\.?|featuring)\s.*$", re.IGNORECASE)
_TAKE = re.compile(r"\b(live|demo|re-?recorded|edit)\b", re.IGNORECASE)
_JOIN = re.compile(r"\s*(?:[,&+/;]|\b(?:feat|ft)\b\.?|\b(?:featuring|with|and|x|vs|meets|presents)\b\.?)\s*", re.IGNORECASE)


def fold(text: str) -> str:
    """'Şımarık' -> 'simarik', 'Beyoncé' -> 'beyonce'; other scripts are kept as they are."""
    return _NOT_WORD.sub("", unicodedata.normalize("NFKD", text.lower().translate(_LETTERS)))


def fold_name(text: str) -> str:
    """A name folded with "&" and "and" dropped, which credits use interchangeably: the dump has
    "Joan Jett and the Blackhearts" where the catalog has "Joan Jett & the Blackhearts"."""
    return fold(_NAME_AND.sub(" ", text))


def fold_title(text: str) -> str:
    """A title folded with "&" read as "and", which titles use interchangeably ("Rock & Roll")."""
    return fold(_AMPERSAND.sub(" and ", text))


def clean_title(name: str) -> str:
    """Our titles carry what MusicBrainz keeps elsewhere: "(feat. X)" belongs to the credit there and
    "- 2011 Remaster" to the release."""
    stripped = _DASH_FEAT.sub("", _FEAT.sub("", name)).strip()
    return clean_name(stripped) if stripped else name.strip()


def dropped_version(title: str, cleaned: str) -> str:
    """The other recording our title names: the take its cleaned form no longer names ("live" for
    "Tutti Frutti - Live At Wembley Stadium"), or the version a suffix that cleaning keeps names
    ("- Ao Vivo", "(En Vivo)", "- Canlı", "(Acoustic Version)"; caracal.versions.title_version).
    Nothing for "Live Forever", "Canlı Canlı" or "Bohemian Rhapsody - Remastered"."""
    ours = _TAKE.findall(title)
    if len(ours) > len(_TAKE.findall(cleaned)):
        return ours[-1].lower()
    named = title_version(cleaned)  # what cleaning dropped ("- Single Version", "- Mono") names no other take
    return "" if named == "original" else named


@lru_cache(maxsize=1 << 21)
def _credit_keys(credit: str) -> tuple[str, str, str]:
    """(the whole credit folded, its first credited name, all its names without the joining words).

    The last is what "all of our artists" is compared with: "Justin Bieber feat. Daniel Caesar &
    Giveon" folds to "justinbieberfeatdanielcaesargiveon" whole, which no list of names ever does."""
    parts = [f for f in (fold(p) for p in _JOIN.split(credit)) if f]
    return fold_name(credit), (parts[0] if parts else ""), "".join(parts)


@lru_cache(maxsize=1 << 18)
def credit_names(credit: str, artists: int = 2) -> tuple[frozenset[str], frozenset[str]]:
    """(the names the credit leads with, every name in it).

    Every way a credit reads as one name: each credited part and every run of neighbouring parts,
    because an artist's own name may hold a joining word ("Florence + the Machine" beside another).
    The first set keeps only the runs that start the credit. Our artist found there is the recording's
    own artist; found only further in, it is a guest, and the recording is as likely someone else's:
    "I Hate Myself for Loving You" credited to "Dolly Parton feat. Joan Jett & the Blackhearts" is
    Dolly Parton's cover, not the 1988 single.

    `artists` is how many artists the dump credits. One means the whole credit is one name, joining
    word and all: "Simon & Garfunkel" is a duo, not a Simon who happens to have a guest."""
    whole = fold_name(credit)
    if artists < 2:
        return frozenset({whole} - {""}), frozenset({whole} - {""})
    parts = [p for p in (fold(x) for x in _JOIN.split(credit)) if p]
    lead = {whole} | {"".join(parts[:j]) for j in range(1, len(parts) + 1)}
    every = set(lead) | {"".join(parts[i:j]) for i in range(len(parts)) for j in range(i + 1, len(parts) + 1)}
    return frozenset(lead - {""}), frozenset(every - {""})


@dataclass(frozen=True, slots=True)
class Song:
    track_id: str
    title: str
    artist: str  # the first credited artist
    artists: tuple[str, ...] = ()  # all of them, when known
    length_ms: int = 0  # 0 when unknown


@dataclass(slots=True)
class Match:
    track_id: str
    recording_mbid: str
    artist_mbids: tuple[str, ...]
    release_mbid: str
    stage: str  # exact | credit | guest | fuzzy
    similarity: float  # 100 unless fuzzy; for fuzzy, the rapidfuzz ratio that let the match through
    mb_artist: str
    mb_title: str
    score: int
    version: str = ""  # the take our title names, dropped before comparing: live, demo, edit, re-recorded
    record_version: str = ""  # the version of its group the song is given, once the groups are read
    representative: str = ""  # the recording that stands for that version
    length_ok: bool | None = None  # one of that version's recordings is as long as ours; None: lengths unknown

    @property
    def wanted(self) -> str:
        """The version our title names: the take it named, or the original."""
        return TAKES.get(self.version, "original")

    @property
    def certain(self) -> bool:
        """May this match be carried over without a person looking at it?"""
        if self.stage not in ("exact", "credit"):
            return False
        if self.record_version:
            return self.record_version == self.wanted
        return not self.version


def match_recordings(dump: Path, songs: Iterable[Song], progress: Callable[[int, int], None] | None = None) -> dict[str, Match]:
    """The best recording for each song that has one, by names alone, in a single pass over the dump."""
    return {tid: found[0] for tid, found in match_candidates(dump, songs, progress, per_song=1).items()}


def match_candidates(
    dump: Path, songs: Iterable[Song], progress: Callable[[int, int], None] | None = None, per_song: int = PER_SONG
) -> dict[str, list[Match]]:
    """Up to `per_song` recordings for each song that has any, best first by stage, similarity and the
    dump's score, in a single pass over the canonical dump."""
    songs = list(songs)
    keys: list[tuple[str, str, str]] = []
    versions: list[str] = []
    by_title: dict[str, list[int]] = defaultdict(list)
    by_pair: dict[tuple[str, str], list[int]] = defaultdict(list)
    titles_of: dict[str, set[str]] = defaultdict(set)
    for i, s in enumerate(songs):
        cleaned = clean_title(s.title)
        versions.append(dropped_version(s.title, cleaned))
        t, a = fold_title(cleaned), fold_name(s.artist)
        full = "".join(fold_name(x) for x in s.artists) if len(s.artists) > 1 else ""
        keys.append((t, a, full))
        if not t or not a:
            continue
        by_title[t].append(i)
        for who in {a, full} - {""}:
            by_pair[(t, who)].append(i)
            if len(t) >= MIN_FUZZY_LEN:
                titles_of[who].add(t)
    near_titles = {who: sorted(ts) for who, ts in titles_of.items()}
    best: dict[int, dict[str, tuple[tuple, Match]]] = defaultdict(dict)

    def offer(i: int, stage: str, sim: float, row: list[str], col: dict[str, int]) -> None:
        try:
            score = int(row[col["score"]])
        except ValueError:
            return
        rank = (STAGES.index(stage), -sim, score)
        recording = row[col["recording_mbid"]]
        held = best[i]
        if recording in held:
            if held[recording][0] <= rank:
                return
        elif len(held) >= per_song:
            worst = max(held, key=lambda r: held[r][0])
            if held[worst][0] <= rank:
                return
            del held[worst]
        held[recording] = (
            rank,
            Match(
                track_id=songs[i].track_id,
                recording_mbid=recording,
                artist_mbids=tuple(x for x in re.split(r"[,\s]+", row[col["artist_mbids"]]) if x),
                release_mbid=row[col["release_mbid"]],
                stage=stage,
                similarity=float(sim),
                mb_artist=row[col["artist_credit_name"]],
                mb_title=row[col["recording_name"]],
                score=score,
                version=versions[i],
            ),
        )

    csv.field_size_limit(10**9)
    with dump.open(newline="", encoding="utf-8", errors="replace") as fh:
        rd = csv.reader(fh)
        col = {c: k for k, c in enumerate(next(rd))}
        c_credit, c_title, c_ids = col["artist_credit_name"], col["recording_name"], col["artist_mbids"]
        for n, row in enumerate(rd):
            if progress is not None and n % 5_000_000 == 0:
                progress(n, len(best))
            credit = row[c_credit]
            t = fold_title(row[c_title])
            whole, first, joined = _credit_keys(credit)
            if t in by_title:
                names = None
                for i in by_title[t]:
                    _, a, full = keys[i]
                    if a == whole or (full and full in (whole, joined)):
                        offer(i, "exact", 100.0, row, col)
                        continue
                    names = names if names is not None else credit_names(credit, row[c_ids].count(",") + 1)
                    lead, every = names
                    if a in lead:
                        offer(i, "credit", 100.0, row, col)
                    elif a in every:
                        offer(i, "guest", 100.0, row, col)
                    elif len(a) >= MIN_FUZZY_LEN:
                        sim = max((fuzz.ratio(a, x) for x in every if len(x) >= MIN_FUZZY_LEN), default=0.0)
                        if sim >= FUZZY_ARTIST:
                            offer(i, "fuzzy", sim, row, col)
            if len(t) < MIN_FUZZY_LEN:
                continue
            for who in {whole, first}:
                if who not in near_titles:
                    continue
                for wanted, sim, _ in process.extract(
                    t, near_titles[who], scorer=fuzz.ratio, score_cutoff=FUZZY_TITLE, limit=None
                ):
                    if wanted != t:
                        for i in by_pair[(wanted, who)]:
                            offer(i, "fuzzy", sim, row, col)
    return {songs[i].track_id: [m for _, m in sorted(held.values(), key=lambda x: x[0])] for i, held in best.items() if held}


def choose(candidates: list[Match], groups: Mapping[str, list[Version]], length_ms: int = 0) -> Match:
    """The candidate a song takes once the candidates' groups are read, with the version it is given.

    A candidate's fit is 0 when its group holds the version our title names with a recording as
    long as ours, 1 when it holds that version at all, 2 otherwise. Candidates that can be certain
    (exact or credit, fit 0 or 1) come first, by fit, then stage, similarity and the dump's score.
    When there are none, the rest are ordered by fit before their stage, so review sees the
    candidate that fits best. A song is given the version its title names when the group holds it,
    else the canonical recording's own."""

    def versions_of(m: Match) -> list[Version]:
        """The candidate's group, its versions named by the dump's own title where it names one."""
        named = title_version(m.mb_title)
        group = groups.get(m.recording_mbid) or []
        return [replace(v, version=named) if v.version == "original" else v for v in group] if named != "original" else group

    def fit(m: Match) -> tuple[int, Version | None]:
        held = next((v for v in versions_of(m) if v.version == m.wanted), None)
        if held is None:
            return 2, None
        return (0 if held.as_long_as(length_ms, LENGTH_TOLERANCE_MS) else 1), held

    def rank(judged: tuple[Match, int, Version | None]) -> tuple:
        m, f, _ = judged
        tail = (STAGES.index(m.stage), -m.similarity, m.score)
        return (0, f, *tail) if _CLASS[m.stage] == 0 and f < 2 else (1, f, _CLASS[m.stage], *tail)

    m, _, held = min(((m, *fit(m)) for m in candidates), key=rank)
    group = versions_of(m)
    given = held or (group[0] if group else None)
    if given is None:
        return m
    return replace(
        m,
        record_version=given.version,
        representative=given.representative,
        length_ok=given.as_long_as(length_ms, LENGTH_TOLERANCE_MS),
    )
