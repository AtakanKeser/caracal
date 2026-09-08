"""Map catalog tracks to playable YouTube videos.

Two search back-ends, chosen by configuration:
  data_api  YouTube Data API v3 (needs YOUTUBE_API_KEY; 100 quota units per search)
  ytdlp     yt-dlp's `ytsearch` extractor (no key, slower, unofficial)
In "auto" mode the Data API is used when a key exists and yt-dlp takes over when the
key is missing or the daily quota is exhausted.

Candidates are ranked by how well the title carries the song and artist, how close the
duration is, and a few tell-tale words (official audio good, karaoke bad). A pick must
clear a minimum score, otherwise the track is reported as unavailable rather than playing
the wrong song. The final pick is verified with YouTube's oEmbed endpoint, which answers
401/403/404 for videos that cannot be embedded, so the player almost never hits an error.
Results are cached in the video_links table; videos the embed still refuses are remembered.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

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


class YtDlpResolver:
    name = "ytdlp"

    def __init__(self):
        import yt_dlp

        self._ydl = yt_dlp.YoutubeDL(
            {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "extract_flat": True,
                "noplaylist": True,
                "socket_timeout": 10,
            }
        )

    def search(self, query: str, limit: int = 5) -> list[VideoCandidate]:
        info = self._ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
        out: list[VideoCandidate] = []
        for e in (info or {}).get("entries", []) or []:
            if not e or not e.get("id"):
                continue
            dur = e.get("duration")
            out.append(
                VideoCandidate(
                    video_id=str(e["id"]),
                    title=str(e.get("title") or ""),
                    duration_s=int(dur) if isinstance(dur, (int, float)) else None,
                    channel=e.get("channel") or e.get("uploader"),
                    live=str(e.get("live_status") or "") in ("is_live", "is_upcoming", "post_live"),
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


class VideoService:
    def __init__(self, settings: Settings | None = None, resolvers: list | None = None, checker: OEmbedChecker | None = None):
        s = settings or get_settings()
        if resolvers is not None:
            self.resolvers = resolvers
        else:
            self.resolvers = []
            if s.youtube_resolver in ("auto", "data_api") and s.youtube_api_key:
                self.resolvers.append(DataApiResolver(s.youtube_api_key))
            if s.youtube_resolver in ("auto", "ytdlp") or not self.resolvers:
                self.resolvers.append(YtDlpResolver())
        self.checker = checker if checker is not None else (OEmbedChecker() if s.youtube_verify_embeds else None)
        self._quota_hit: set[str] = set()

    @property
    def active(self) -> str:
        return ",".join(r.name for r in self.resolvers if r.name not in self._quota_hit)

    def _search(self, track: Track) -> tuple[list[VideoCandidate], str | None]:
        for r in self.resolvers:
            if r.name in self._quota_hit:
                continue
            try:
                candidates = r.search(search_query(track), limit=6)
                if candidates:
                    return candidates, r.name
            except QuotaExceeded:
                log.warning("YouTube Data API quota exhausted, switching to yt-dlp for the rest of the day")
                self._quota_hit.add(r.name)
            except Exception as exc:  # network / parsing
                log.warning("resolver %s failed for %s: %s", r.name, track.id, exc)
        return [], None

    def resolve(self, track: Track, session: Session, force: bool = False) -> VideoLink | None:
        link = session.get(VideoLink, track.id)
        if link and not force:
            if link.video_id and link.video_id not in (link.bad_video_ids or []):
                return link
            if link.unavailable and (utcnow() - link.resolved_at.replace(tzinfo=utcnow().tzinfo)).days < 7:
                return None
        exclude = set(link.bad_video_ids or []) if link else set()

        candidates, source = self._search(track)
        best = None
        for cand in rank_candidates(track, candidates, exclude):
            if self.checker is not None and self.checker.embeddable(cand.video_id) is False:
                exclude.add(cand.video_id)
                log.info("video %s for %s is not embeddable, trying the next candidate", cand.video_id, track.id)
                continue
            best = cand
            break

        if link is None:
            link = VideoLink(track_id=track.id, bad_video_ids=[])
            session.add(link)
        link.bad_video_ids = sorted(exclude)
        link.resolved_at = utcnow()
        link.source = source
        if best is None:
            link.video_id = None
            link.unavailable = True
            session.commit()
            return None
        link.video_id = best.video_id
        link.title = best.title
        link.duration_s = best.duration_s
        link.unavailable = False
        session.commit()
        return link

    def report_unplayable(self, track: Track, video_id: str, session: Session) -> VideoLink | None:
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
        return self.resolve(track, session, force=True)


_service: VideoService | None = None


def get_video_service() -> VideoService:
    global _service
    if _service is None:
        _service = VideoService()
    return _service


def set_video_service(svc: VideoService | None) -> None:
    global _service
    _service = svc
