"""Map catalog tracks to playable YouTube videos.

Two search back-ends, chosen by configuration:
  data_api  YouTube Data API v3 (needs YOUTUBE_API_KEY; 100 quota units per search)
  ytdlp     yt-dlp's `ytsearch` extractor (no key, slower, unofficial)
In "auto" mode the Data API is used when a key exists and yt-dlp takes over when the
key is missing or the daily quota is exhausted. Results are cached in the video_links table.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from fennec.catalog import Track
from fennec.config import Settings, get_settings
from fennec.db import VideoLink, utcnow

log = logging.getLogger("fennec.youtube")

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
)
GOOD_WORDS = ("official", "audio", "lyrics", "lyric", "topic", "provided to youtube")


@dataclass(slots=True)
class VideoCandidate:
    video_id: str
    title: str
    duration_s: int | None
    channel: str | None


class QuotaExceeded(Exception):
    pass


def search_query(track: Track) -> str:
    return f"{track.primary_artist} - {track.name}"


def pick_best(track: Track, candidates: list[VideoCandidate], exclude: set[str]) -> VideoCandidate | None:
    """Rank candidates by title match and duration closeness; penalise covers, karaoke and loops."""
    target_s = track.duration_ms / 1000.0
    best, best_score = None, -1e9
    for c in candidates:
        if c.video_id in exclude:
            continue
        title = c.title.lower()
        score = 0.0
        score += 0.6 * fuzz.partial_ratio(track.name.lower(), title) / 100.0
        score += 0.4 * fuzz.partial_ratio(track.primary_artist.lower(), title + " " + (c.channel or "").lower()) / 100.0
        if c.duration_s:
            rel = abs(c.duration_s - target_s) / max(target_s, 1.0)
            score += 0.5 * max(0.0, 1.0 - rel * 3)  # full bonus at exact length, gone at +-33 %
            if c.duration_s > target_s * 2.5 or c.duration_s < 45:
                score -= 0.8  # loops / compilations / shorts
        if any(w in title for w in BAD_WORDS) and not any(w in track.name.lower() for w in BAD_WORDS):
            score -= 0.7
        if any(w in title for w in GOOD_WORDS) or (c.channel and c.channel.lower().endswith(" - topic")):
            score += 0.15
        if score > best_score:
            best, best_score = c, score
    return best


# ---------------------------------------------------------------- back-ends


class DataApiResolver:
    name = "data_api"

    def __init__(self, api_key: str):
        import httpx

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
                )
            )
        return out


def _iso8601_seconds(s: str) -> int:
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x) if x else 0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


# ---------------------------------------------------------------- service


class VideoService:
    def __init__(self, settings: Settings | None = None, resolvers: list | None = None):
        s = settings or get_settings()
        if resolvers is not None:
            self.resolvers = resolvers
        else:
            self.resolvers = []
            if s.youtube_resolver in ("auto", "data_api") and s.youtube_api_key:
                self.resolvers.append(DataApiResolver(s.youtube_api_key))
            if s.youtube_resolver in ("auto", "ytdlp") or not self.resolvers:
                self.resolvers.append(YtDlpResolver())
        self._quota_hit: set[str] = set()

    @property
    def active(self) -> str:
        return ",".join(r.name for r in self.resolvers if r.name not in self._quota_hit)

    def resolve(self, track: Track, session: Session, force: bool = False) -> VideoLink | None:
        link = session.get(VideoLink, track.id)
        if link and not force:
            if link.video_id and link.video_id not in (link.bad_video_ids or []):
                return link
            if link.unavailable and (utcnow() - link.resolved_at.replace(tzinfo=utcnow().tzinfo)).days < 7:
                return None
        exclude = set(link.bad_video_ids or []) if link else set()

        candidates: list[VideoCandidate] = []
        source = None
        for r in self.resolvers:
            if r.name in self._quota_hit:
                continue
            try:
                candidates = r.search(search_query(track), limit=6)
                source = r.name
                if candidates:
                    break
            except QuotaExceeded:
                log.warning("YouTube Data API quota exhausted, switching to yt-dlp for the rest of the day")
                self._quota_hit.add(r.name)
            except Exception as exc:  # network / parsing
                log.warning("resolver %s failed for %s: %s", r.name, track.id, exc)

        best = pick_best(track, candidates, exclude)
        if link is None:
            link = VideoLink(track_id=track.id, bad_video_ids=list(exclude))
            session.add(link)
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
