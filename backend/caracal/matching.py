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
dump cannot tell from the studio one by its name: such a match keeps its stage, says which version
it could not check, and goes to review. On 2026-10-14 such matches agreed in length with the
recording they found 54 % of the time (87 checked), against 94 % for the other exact matches.

Among the recordings a stage accepts, the lowest score in the canonical dump wins: the dump ranks a
song's recordings so the canonical release comes first.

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
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

from caracal.youtube import clean_name

STAGES = ("exact", "credit", "guest", "fuzzy")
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
    """The other recording our title names and its cleaned form no longer does: "live" for "Tutti
    Frutti - Live At Wembley Stadium", nothing for "Live Forever" or "Bohemian Rhapsody - Remastered"."""
    ours = _TAKE.findall(title)
    return ours[-1].lower() if len(ours) > len(_TAKE.findall(cleaned)) else ""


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
    version: str = ""  # the other recording our title named, which the dump could not confirm: live, demo, edit

    @property
    def certain(self) -> bool:
        """May this match be carried over without a person looking at it?"""
        return self.stage in ("exact", "credit") and not self.version


def match_recordings(dump: Path, songs: Iterable[Song], progress: Callable[[int, int], None] | None = None) -> dict[str, Match]:
    """The best recording for each song that has one, in a single pass over the canonical dump."""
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
    best: dict[int, tuple[tuple, Match]] = {}

    def offer(i: int, stage: str, sim: float, row: list[str], col: dict[str, int]) -> None:
        try:
            score = int(row[col["score"]])
        except ValueError:
            return
        rank = (STAGES.index(stage), -sim, score)
        if i in best and best[i][0] <= rank:
            return
        best[i] = (
            rank,
            Match(
                track_id=songs[i].track_id,
                recording_mbid=row[col["recording_mbid"]],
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
    return {songs[i].track_id: m for i, (_, m) in best.items()}
