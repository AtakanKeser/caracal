"""Map catalog tracks to playable YouTube videos.

One search back-end: the YouTube Data API v3 (needs YOUTUBE_API_KEY; a search costs 100 of the
10,000 units a project gets a day, so about a hundred first-time matches). Without a key there is
no YouTube mode at all, and when the day's quota is spent the songs already matched keep playing
while the rest are unavailable *for now* — nothing else is asked instead.

There used to be a second back-end, yt-dlp's `ytsearch`, which took over in both cases. It read
YouTube's internal search endpoint, which the API Services terms, the Developer Policies (III.D
undocumented APIs, III.E scraping, III.I any technology other than the API Services) and
robots.txt all rule out, and reaching for it *because* the quota had run out was a breach of its
own. It is removed rather than switched off, so no setting can bring it back.

Candidates are ranked by how well the title carries the song and artist, how close the
duration is, and a few tell-tale words (official audio good, karaoke bad). A pick must
clear a minimum score, otherwise the track is reported as unavailable rather than playing
the wrong song. The final pick is verified with YouTube's oEmbed endpoint, which answers
401/403/404 for videos that cannot be embedded, so the player almost never hits an error.
Results are cached in the video_links table; videos the embed still refuses are remembered.

A song may come with videos already known: MusicBrainz's editors attach them to recordings
(scripts/extract_mb_links.py, map_record_links.py). Those are checked first with videos.list, one
unit for up to fifty against a search's hundred, and a public, embeddable video not made for kids
needs only KNOWN_MIN_SCORE of a search hit's evidence. The search runs only when none passes.
A cached row is handed out only while the back-end that wrote it is still configured, which is
what keeps the scraper's old rows out of the player until they are purged.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from caracal.catalog import Track
from caracal.config import Settings, get_settings
from caracal.db import VideoLink, utcnow

log = logging.getLogger("caracal.youtube")

BAD_WORDS = (
    "karaoke",
    "cover",
    "reaction",
    "8d",
    "slowed",
    "sped up",
    "nightcore",
    "1 hour",
    "one hour",
    "10 hours",
    "tutorial",
    "lesson",
    "instrumental version",
    "backing track",
    "#shorts",
    "remix",
)
GOOD_WORDS = ("official", "audio", "lyrics", "lyric", "topic", "provided to youtube")
MIN_SCORE = 1.0  # below this the best candidate is probably a different song
KNOWN_MIN_SCORE = 0.5  # a video attached to the recording itself needs half a search hit's evidence
MIN_DURATION_S = 60  # shorts and stingers
NAME_SUFFIX_RE = re.compile(
    r"\s*[-(\[]\s*(?:\d{4}\s+)?(remaster(?:ed)?|mono|stereo|single version|album version|radio edit|"
    r"live|bonus track|deluxe|re-?recorded|version|edit|mix|demo|from [^)\]]+)[^-(\[]*[)\]]?\s*$",
    re.IGNORECASE,
)


@dataclass(slots=True)
class VideoCandidate:
    video_id: str
    title: str
    duration_s: int | None
    channel: str | None
    live: bool = False


class QuotaExceeded(Exception):
    pass


def clean_name(name: str) -> str:
    """'Bohemian Rhapsody - Remastered 2011' -> 'Bohemian Rhapsody' (loop for stacked suffixes)."""
    out = name.strip()
    for _ in range(3):
        stripped = NAME_SUFFIX_RE.sub("", out).strip()
        if stripped == out or not stripped:
            break
        out = stripped
    return out or name.strip()


def search_query(track: Track) -> str:
    return f"{track.primary_artist} - {clean_name(track.name)}"


def score_candidate(track: Track, c: VideoCandidate) -> float:
    """Higher is better. Roughly: 0.6 song title + 0.4 artist + 0.5 duration + small hints."""
    if c.live or (c.duration_s is not None and c.duration_s < MIN_DURATION_S):
        return -1e9
    title = c.title.lower()
    haystack = title + " " + (c.channel or "").lower()
    name = clean_name(track.name).lower()
    name_match = max(fuzz.partial_ratio(name, title), fuzz.token_set_ratio(name, title)) / 100.0
    artist_match = fuzz.partial_ratio(track.primary_artist.lower(), haystack) / 100.0
    score = 0.6 * name_match + 0.4 * artist_match
    target_s = track.duration_ms / 1000.0
    if c.duration_s:
        rel = abs(c.duration_s - target_s) / max(target_s, 1.0)
        score += 0.5 * max(0.0, 1.0 - rel * 3)  # full bonus at exact length, gone at +-33 %
        if c.duration_s > target_s * 2.5:
            score -= 0.8  # loops / compilations / full albums
    if any(w in title for w in BAD_WORDS) and not any(w in name for w in BAD_WORDS):
        score -= 0.7
    if any(w in title for w in GOOD_WORDS) or (c.channel and c.channel.lower().endswith(" - topic")):
        score += 0.15
    if name_match < 0.5:
        score -= 0.5  # the song title is not really in there
    return score


def pick_best(track: Track, candidates: list[VideoCandidate], exclude: set[str]) -> VideoCandidate | None:
    ranked = rank_candidates(track, candidates, exclude)
    return ranked[0] if ranked else None


def rank_candidates(track: Track, candidates: list[VideoCandidate], exclude: set[str]) -> list[VideoCandidate]:
    """Candidates that clear MIN_SCORE, best first."""
    scored = [(score_candidate(track, c), c) for c in candidates if c.video_id not in exclude]
    scored.sort(key=lambda sc: -sc[0])
    return [c for s, c in scored if s >= MIN_SCORE]


# ---------------------------------------------------------------- back-ends


class DataApiResolver:
    name = "data_api"

    def __init__(self, api_key: str):
        self.key = api_key
        self.http = httpx.Client(base_url="https://www.googleapis.com/youtube/v3", timeout=10.0)

    def search(self, query: str, limit: int = 5) -> list[VideoCandidate]:
        r = self.http.get(
            "/search",
            params={
                "part": "snippet",
                "type": "video",
                "videoCategoryId": "10",
                "videoEmbeddable": "true",
                "videoSyndicated": "true",
                "maxResults": limit,
                "q": query,
                "key": self.key,
            },
        )
        if r.status_code == 403 and "quota" in r.text.lower():
            raise QuotaExceeded(r.text[:200])
        r.raise_for_status()
        items = r.json().get("items", [])
        ids = [it["id"]["videoId"] for it in items if it.get("id", {}).get("videoId")]
        durations: dict[str, int] = {}
        if ids:
            r2 = self.http.get("/videos", params={"part": "contentDetails", "id": ",".join(ids), "key": self.key})
            if r2.status_code == 200:
                for v in r2.json().get("items", []):
                    durations[v["id"]] = _iso8601_seconds(v.get("contentDetails", {}).get("duration", ""))
        return [
            VideoCandidate(
                video_id=it["id"]["videoId"],
                title=it["snippet"]["title"],
                duration_s=durations.get(it["id"]["videoId"]),
                channel=it["snippet"].get("channelTitle"),
                live=it["snippet"].get("liveBroadcastContent", "none") != "none",
            )
            for it in items
            if it.get("id", {}).get("videoId")
        ]

    def check(self, video_ids: list[str]) -> list[VideoCandidate]:
        """Of these videos (up to fifty, one unit), the ones that may be played here: public,
        embeddable and not made for kids, with their titles and lengths."""
        r = self.http.get(
            "/videos", params={"part": "snippet,status,contentDetails", "id": ",".join(video_ids[:50]), "key": self.key}
        )
        if r.status_code == 403 and "quota" in r.text.lower():
            raise QuotaExceeded(r.text[:200])
        r.raise_for_status()
        out: list[VideoCandidate] = []
        for v in r.json().get("items", []):
            status, snippet = v.get("status", {}), v.get("snippet", {})
            if status.get("privacyStatus") != "public" or not status.get("embeddable") or status.get("madeForKids"):
                continue
            out.append(
                VideoCandidate(
                    video_id=v["id"],
                    title=snippet.get("title", ""),
                    duration_s=_iso8601_seconds(v.get("contentDetails", {}).get("duration", "")),
                    channel=snippet.get("channelTitle"),
                    live=snippet.get("liveBroadcastContent", "none") != "none",
                )
            )
        return out


def _iso8601_seconds(s: str) -> int:
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x) if x else 0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


# ---------------------------------------------------------------- embeddability


class OEmbedChecker:
    """YouTube's oEmbed endpoint needs no key and refuses videos that cannot be embedded."""

    def __init__(self):
        self.http = httpx.Client(timeout=6.0)

    def embeddable(self, video_id: str) -> bool | None:
        """True / False, or None when the check itself failed (network) and should not block."""
        try:
            r = self.http.get(
                "https://www.youtube.com/oembed",
                params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            )
        except httpx.HTTPError:
            return None
        if r.status_code == 200:
            return True
        if r.status_code in (401, 403, 404):
            return False
        return None


# ---------------------------------------------------------------- service


PACIFIC = ZoneInfo("America/Los_Angeles")  # the Data API's quota day ends at midnight Pacific


def next_quota_day(now: datetime) -> datetime:
    """When a quota spent at `now` comes back."""
    local = now.astimezone(PACIFIC)
    return (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


class VideoService:
    def __init__(self, settings: Settings | None = None, resolvers: list | None = None, checker: OEmbedChecker | None = None):
        s = settings or get_settings()
        if resolvers is not None:
            self.resolvers = resolvers
        else:
            self.resolvers = [DataApiResolver(s.youtube_api_key)] if s.youtube_api_key else []
        self.checker = checker if checker is not None else (OEmbedChecker() if s.youtube_verify_embeds else None)
        self._quota_until: datetime | None = None

    @property
    def available(self) -> bool:
        """Is there a back-end to ask at all? False means YouTube mode is off, not that a song is missing."""
        return bool(self.resolvers)

    @property
    def active(self) -> str:
        return ",".join(r.name for r in self.resolvers) or "off"

    def _quota_spent(self) -> bool:
        if self._quota_until is None:
            return False
        if utcnow() >= self._quota_until:
            self._quota_until = None
            return False
        return True

    def _search(self, track: Track) -> tuple[list[VideoCandidate], str | None, bool]:
        """(candidates, back-end name, asked). `asked` is False when nothing could be asked — no key,
        the day's quota spent, the API unreachable — which says nothing about the song."""
        if self._quota_spent():
            return [], None, False
        for r in self.resolvers:
            try:
                return r.search(search_query(track), limit=6), r.name, True
            except QuotaExceeded:
                self._quota_until = next_quota_day(utcnow())
                log.warning("YouTube Data API quota spent: matched songs keep playing, new ones wait until %s", self._quota_until)
                return [], None, False
            except Exception as exc:  # network / parsing
                log.warning("resolver %s failed for %s: %s", r.name, track.id, exc)
        return [], None, False

    def _check(self, video_ids: list[str]) -> tuple[list[VideoCandidate], str | None, bool]:
        """(the playable ones among known videos, back-end name, asked), as _search answers."""
        if self._quota_spent():
            return [], None, False
        for r in self.resolvers:
            if not hasattr(r, "check"):
                continue
            try:
                return r.check(video_ids), r.name, True
            except QuotaExceeded:
                self._quota_until = next_quota_day(utcnow())
                log.warning("YouTube Data API quota spent: matched songs keep playing, new ones wait until %s", self._quota_until)
                return [], None, False
            except Exception as exc:  # network / parsing
                log.warning("resolver %s could not check videos for %s: %s", r.name, video_ids[:3], exc)
        return [], None, False

    def resolve(self, track: Track, session: Session, force: bool = False, known: list[str] | None = None) -> VideoLink | None:
        link = session.get(VideoLink, track.id)
        # A cached row counts only while the back-end that wrote it is still configured. That keeps
        # the 601 rows the scraper wrote (and 31 older ones with no source at all) out of the player:
        # never handed out, never a reason not to search. The API's answer replaces them one by one
        # and scripts/purge_unlicensed.py removes the rest.
        trusted = link is not None and link.source in {r.name for r in self.resolvers}
        if trusted and not force:
            if link.video_id and link.video_id not in (link.bad_video_ids or []):
                return link
            if link.unavailable and (utcnow() - link.resolved_at.replace(tzinfo=utcnow().tzinfo)).days < 7:
                return None
        exclude = set(link.bad_video_ids or []) if link else set()

        best, source = None, None
        fresh = [v for v in dict.fromkeys(known or []) if v not in exclude]
        if fresh:
            checked, source, asked = self._check(fresh)
            if not asked:
                return None  # nothing was asked, so nothing was learned (as below)
            scored = sorted(((score_candidate(track, c), c) for c in checked), key=lambda sc: -sc[0])
            best = self._first_embeddable(track, [c for sc, c in scored if sc >= KNOWN_MIN_SCORE], exclude)
            exclude |= set(fresh) - {c.video_id for c in checked}  # refused by status: not offered again
        if best is None:
            candidates, source, asked = self._search(track)
            if not asked:
                # Nothing was asked, so nothing was learned. Writing "unavailable" here would hide the
                # song for a week over a spent quota or a dropped connection.
                return None
            best = self._first_embeddable(track, rank_candidates(track, candidates, exclude), exclude)

        if link is None:
            link = VideoLink(track_id=track.id, bad_video_ids=[])
            session.add(link)
        link.bad_video_ids = sorted(exclude)
        link.resolved_at = utcnow()
        link.source = source
        # every field is written, found or not: a row the scraper filled must not keep its title
        # and length under the API's name
        link.video_id = best.video_id if best else None
        link.title = best.title if best else None
        link.duration_s = best.duration_s if best else None
        link.unavailable = best is None
        session.commit()
        return link if best else None

    def _first_embeddable(self, track: Track, ranked: list[VideoCandidate], exclude: set[str]) -> VideoCandidate | None:
        for cand in ranked:
            if cand.video_id in exclude:
                continue
            if self.checker is not None and self.checker.embeddable(cand.video_id) is False:
                exclude.add(cand.video_id)
                log.info("video %s for %s is not embeddable, trying the next candidate", cand.video_id, track.id)
                continue
            return cand
        return None

    def report_unplayable(
        self, track: Track, video_id: str, session: Session, known: list[str] | None = None
    ) -> VideoLink | None:
        """The embedded player refused this video; remember it and find another one."""
        link = session.get(VideoLink, track.id)
        if link is None:
            link = VideoLink(track_id=track.id, bad_video_ids=[])
            session.add(link)
        bad = list(link.bad_video_ids or [])
        if video_id not in bad:
            bad.append(video_id)
        link.bad_video_ids = bad
        link.video_id = None
        session.commit()
        return self.resolve(track, session, force=True, known=known)


_service: VideoService | None = None


def get_video_service() -> VideoService:
    global _service
    if _service is None:
        _service = VideoService()
    return _service


def set_video_service(svc: VideoService | None) -> None:
    global _service
    _service = svc
