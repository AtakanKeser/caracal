"""30-second previews, artwork and store identifiers for the free tier.

Two public, key-less providers:

* iTunes Search API – preview clip (m4a), artwork, the Apple Music catalog id (the same id
  MusicKit uses for full playback) and a store link that can carry an affiliate token.
  Storefront-aware. Rate limited to roughly 20 requests a minute per IP.
* Deezer search – preview clip (mp3), artwork and a track link. Generous limits (50 requests
  per 5 seconds). Used when iTunes is rate limited or has no convincing match.

Previews are Apple's / Deezer's promotional clips, so they may be played anywhere, including
in the background on phones. Results are cached per track and storefront; a temporary
rate-limit failure is never cached as "unavailable".

**A Deezer preview URL is signed and stops serving after about a quarter of an hour.** Measured on
the cached links, by how old each one was: 20 of 20 still served under fifteen minutes, 1 of 10
between fifteen and thirty, and 0 of 40 beyond half an hour. iTunes' URLs keep serving for months.
So a Deezer link may be cached — the *match* is worth keeping, and re-finding it costs a search —
but it may not be handed out once it is stale, or the listener gets a dead clip, the player reports
a load failure and the queue skips the song. Thirty thousand of them were being served that way.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

import httpx
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from caracal.catalog import Track
from caracal.db import PreviewLink, TrackFact, utcnow
from caracal.youtube import clean_name

log = logging.getLogger("caracal.previews")

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
DEEZER_SEARCH_URL = "https://api.deezer.com/search"
# providers whose clip URLs expire, and how long a cached one may still be handed out. Ten minutes
# sits inside the band where every link measured still served, with room for a slow client.
PERISHABLE = {"deezer"}
FRESH_FOR = timedelta(minutes=10)
MIN_SCORE = 1.0
BAD_WORDS = ("karaoke", "tribute", "cover", "instrumental", "made famous", "in the style of", "8d", "sped up", "slowed")
DEFAULT_COUNTRY = "us"


class RateLimited(Exception):
    """The provider asked us to slow down; the track is not unavailable, just not resolvable now."""


class PreviewUnavailableNow(Exception):
    """Every provider is rate limited or unreachable at the moment."""


@dataclass(slots=True)
class PreviewCandidate:
    provider: str  # itunes | deezer
    provider_id: int
    title: str
    artist: str
    duration_s: int | None
    preview_url: str
    artwork_url: str | None
    link_url: str | None
    # metadata the store happens to know; the catalog is missing it for most tracks
    year: int | None = None
    genre: str | None = None
    explicit: bool | None = None

    @property
    def apple_id(self) -> int | None:
        return self.provider_id if self.provider == "itunes" else None


def country_for(locale: str | None) -> str:
    """'tr-TR' -> 'tr'; a bare language falls back to a storefront that speaks it."""
    if not locale:
        return DEFAULT_COUNTRY
    parts = locale.replace("_", "-").split("-")
    if len(parts) > 1 and len(parts[-1]) == 2 and parts[-1].isalpha():
        return parts[-1].lower()
    return {
        "tr": "tr",
        "de": "de",
        "fr": "fr",
        "es": "es",
        "it": "it",
        "pt": "br",
        "ja": "jp",
        "ko": "kr",
        "nl": "nl",
        "sv": "se",
        "pl": "pl",
        "ru": "ru",
        "ar": "sa",
        "hi": "in",
        "zh": "cn",
        "el": "gr",
        "he": "il",
        "id": "id",
        "th": "th",
        "vi": "vn",
    }.get(parts[0].lower(), DEFAULT_COUNTRY)


def big_artwork(url: str | None) -> str | None:
    return url.replace("100x100bb", "600x600bb") if url else None


def score_candidate(track: Track, c: PreviewCandidate) -> float:
    name = clean_name(track.name).lower()
    title = c.title.lower()
    name_match = max(fuzz.partial_ratio(name, title), fuzz.token_set_ratio(name, title)) / 100.0
    artist_match = fuzz.partial_ratio(track.primary_artist.lower(), c.artist.lower()) / 100.0
    score = 0.6 * name_match + 0.5 * artist_match
    target_s = track.duration_ms / 1000.0
    if c.duration_s:
        rel = abs(c.duration_s - target_s) / max(target_s, 1.0)
        score += 0.4 * max(0.0, 1.0 - rel * 3)
    if any(w in title or w in c.artist.lower() for w in BAD_WORDS) and not any(w in name for w in BAD_WORDS):
        score -= 0.7
    if name_match < 0.5 or artist_match < 0.4:
        score -= 0.5
    return score


def pick_best(track: Track, candidates: list[PreviewCandidate]) -> PreviewCandidate | None:
    scored = sorted(((score_candidate(track, c), c) for c in candidates), key=lambda sc: -sc[0])
    return scored[0][1] if scored and scored[0][0] >= MIN_SCORE else None


def _remember_facts(session: Session, track: Track, best: PreviewCandidate) -> None:
    """Keep what the store knew about a track we just resolved.

    The datasets behind the catalog left the year blank for 90% of it and the genre for 62%, and a
    preview lookup answers both for free. Written per track, not per storefront: a release year does
    not change between countries.
    """
    if best.year is None and best.genre is None and best.explicit is None:
        return
    session.merge(
        TrackFact(
            track_id=track.id,
            year=best.year,
            genre=best.genre,
            explicit=best.explicit,
            source=best.provider,
            fetched_at=utcnow(),
        )
    )


def _year_of(release_date: object) -> int | None:
    """iTunes gives '2026-06-04T07:00:00Z'; anything else is not worth guessing at."""
    text = str(release_date or "")[:4]
    return int(text) if text.isdigit() and 1900 <= int(text) <= 2100 else None


def _explicit_of(explicitness: object) -> bool | None:
    value = str(explicitness or "")
    return True if value == "explicit" else False if value in ("notExplicit", "cleaned") else None


class ItunesResolver:
    name = "itunes"

    def __init__(self):
        self.http = httpx.Client(timeout=8.0, headers={"User-Agent": "Caracal/1.0"})

    def search(self, track: Track, country: str, limit: int = 6) -> list[PreviewCandidate]:
        term = f"{track.primary_artist} {clean_name(track.name)}"
        r = self.http.get(
            ITUNES_SEARCH_URL, params={"term": term, "entity": "song", "media": "music", "limit": limit, "country": country}
        )
        if r.status_code in (403, 429):
            raise RateLimited(f"itunes {r.status_code}")
        r.raise_for_status()
        out: list[PreviewCandidate] = []
        for it in r.json().get("results", []):
            if it.get("kind") != "song" or not it.get("previewUrl") or not it.get("trackId"):
                continue
            ms = it.get("trackTimeMillis")
            out.append(
                PreviewCandidate(
                    provider="itunes",
                    provider_id=int(it["trackId"]),
                    title=str(it.get("trackName") or ""),
                    artist=str(it.get("artistName") or ""),
                    duration_s=int(ms / 1000) if isinstance(ms, (int, float)) else None,
                    preview_url=str(it["previewUrl"]),
                    artwork_url=big_artwork(it.get("artworkUrl100")),
                    link_url=it.get("trackViewUrl"),
                    year=_year_of(it.get("releaseDate")),
                    genre=str(it.get("primaryGenreName") or "") or None,
                    explicit=_explicit_of(it.get("trackExplicitness")),
                )
            )
        return out


class DeezerResolver:
    name = "deezer"

    def __init__(self):
        self.http = httpx.Client(timeout=8.0, headers={"User-Agent": "Caracal/1.0"})

    def search(self, track: Track, country: str, limit: int = 6) -> list[PreviewCandidate]:
        q = f"{track.primary_artist} {clean_name(track.name)}"
        r = self.http.get(DEEZER_SEARCH_URL, params={"q": q, "limit": limit})
        if r.status_code == 429:
            raise RateLimited("deezer 429")
        r.raise_for_status()
        body = r.json()
        if isinstance(body, dict) and body.get("error"):
            code = body["error"].get("code")
            if code == 4:  # quota limit exceeded
                raise RateLimited("deezer quota")
            return []
        out: list[PreviewCandidate] = []
        for d in body.get("data", []):
            if not d.get("preview") or not d.get("id"):
                continue
            album = d.get("album") or {}
            out.append(
                PreviewCandidate(
                    provider="deezer",
                    provider_id=int(d["id"]),
                    title=str(d.get("title") or ""),
                    artist=str((d.get("artist") or {}).get("name") or ""),
                    duration_s=int(d["duration"]) if isinstance(d.get("duration"), (int, float)) else None,
                    preview_url=str(d["preview"]),
                    artwork_url=album.get("cover_xl") or album.get("cover_big"),
                    link_url=d.get("link"),
                )
            )
        return out


def is_stale(link: PreviewLink) -> bool:
    """Has this cached clip URL stopped serving? True only for providers that sign their URLs."""
    if link.provider not in PERISHABLE or link.resolved_at is None:
        return False
    now = utcnow()
    return now - link.resolved_at.replace(tzinfo=now.tzinfo) > FRESH_FOR


class PreviewService:
    def __init__(self, resolvers: list | None = None):
        self.resolvers = resolvers if resolvers is not None else [ItunesResolver(), DeezerResolver()]

    @property
    def active(self) -> str:
        return ",".join(r.name for r in self.resolvers)

    def _candidates(self, track: Track, country: str) -> tuple[list[PreviewCandidate], bool]:
        """All candidates from providers in order; the flag says whether any provider was rate limited."""
        found: list[PreviewCandidate] = []
        limited = False
        for r in self.resolvers:
            try:
                cands = r.search(track, country)
                if not cands and country != DEFAULT_COUNTRY and r.name == "itunes":
                    cands = r.search(track, DEFAULT_COUNTRY)  # not on the local storefront
            except RateLimited as exc:
                log.warning("preview provider %s rate limited (%s)", r.name, exc)
                limited = True
                continue
            except Exception as exc:  # network / parsing
                log.warning("preview provider %s failed for %s: %s", r.name, track.id, exc)
                limited = True
                continue
            found.extend(cands)
            if pick_best(track, cands) is not None:
                break  # a convincing match from the preferred provider; no need to ask the next
        return found, limited

    def resolve(self, track: Track, country: str, session: Session, force: bool = False) -> PreviewLink | None:
        country = (country or DEFAULT_COUNTRY).lower()[:2]
        link = session.get(PreviewLink, (track.id, country))
        if link and not force:
            if link.preview_url and not is_stale(link):
                return link
            if link.unavailable and (utcnow() - link.resolved_at.replace(tzinfo=utcnow().tzinfo)).days < 7:
                return None
        candidates, limited = self._candidates(track, country)
        best = pick_best(track, candidates)
        if best is None and limited:
            raise PreviewUnavailableNow(track.id)  # do not poison the cache with a temporary failure
        if link is None:
            link = PreviewLink(track_id=track.id, country=country)
            session.add(link)
        link.resolved_at = utcnow()
        if best is None:
            link.preview_url = None
            link.unavailable = True
            session.commit()
            return None
        link.provider = best.provider
        link.apple_track_id = best.apple_id
        link.preview_url = best.preview_url
        link.artwork_url = best.artwork_url
        link.link_url = best.link_url
        link.apple_url = best.link_url if best.provider == "itunes" else None
        link.title = best.title
        link.duration_s = best.duration_s
        link.unavailable = False
        _remember_facts(session, track, best)
        session.commit()
        return link


_service: PreviewService | None = None


def get_preview_service() -> PreviewService:
    global _service
    if _service is None:
        _service = PreviewService()
    return _service


def set_preview_service(svc: PreviewService | None) -> None:
    global _service
    _service = svc
