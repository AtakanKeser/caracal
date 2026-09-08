"""30-second previews, artwork and Apple Music identifiers from the iTunes Search API.

The Search API is public, needs no key, is country-aware and returns for every song a
preview clip (m4a, ~30 s), album artwork, the Apple Music catalog id (the same id MusicKit
uses for full playback) and a store link that can carry an affiliate token. It is the free
tier's sound source: previews may be played anywhere, including in the background on phones,
because they are Apple's promotional clips. Results are cached per track and storefront.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from caracal.catalog import Track
from caracal.db import PreviewLink, utcnow
from caracal.youtube import clean_name

log = logging.getLogger("caracal.previews")

SEARCH_URL = "https://itunes.apple.com/search"
MIN_SCORE = 1.0
BAD_WORDS = ("karaoke", "tribute", "cover", "instrumental", "made famous", "in the style of", "8d", "sped up", "slowed")
DEFAULT_COUNTRY = "us"


@dataclass(slots=True)
class PreviewCandidate:
    apple_id: int
    title: str
    artist: str
    duration_s: int | None
    preview_url: str
    artwork_url: str | None
    apple_url: str | None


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


class ItunesResolver:
    name = "itunes"

    def __init__(self):
        self.http = httpx.Client(timeout=8.0, headers={"User-Agent": "Caracal/1.0"})

    def search(self, track: Track, country: str, limit: int = 6) -> list[PreviewCandidate]:
        term = f"{track.primary_artist} {clean_name(track.name)}"
        r = self.http.get(
            SEARCH_URL, params={"term": term, "entity": "song", "media": "music", "limit": limit, "country": country}
        )
        r.raise_for_status()
        out: list[PreviewCandidate] = []
        for it in r.json().get("results", []):
            if it.get("kind") != "song" or not it.get("previewUrl") or not it.get("trackId"):
                continue
            ms = it.get("trackTimeMillis")
            out.append(
                PreviewCandidate(
                    apple_id=int(it["trackId"]),
                    title=str(it.get("trackName") or ""),
                    artist=str(it.get("artistName") or ""),
                    duration_s=int(ms / 1000) if isinstance(ms, (int, float)) else None,
                    preview_url=str(it["previewUrl"]),
                    artwork_url=big_artwork(it.get("artworkUrl100")),
                    apple_url=it.get("trackViewUrl"),
                )
            )
        return out


class PreviewService:
    def __init__(self, resolver: ItunesResolver | None = None):
        self.resolver = resolver or ItunesResolver()

    def resolve(self, track: Track, country: str, session: Session, force: bool = False) -> PreviewLink | None:
        country = (country or DEFAULT_COUNTRY).lower()[:2]
        link = session.get(PreviewLink, (track.id, country))
        if link and not force:
            if link.preview_url:
                return link
            if link.unavailable and (utcnow() - link.resolved_at.replace(tzinfo=utcnow().tzinfo)).days < 7:
                return None
        candidates: list[PreviewCandidate] = []
        try:
            candidates = self.resolver.search(track, country)
            if not candidates and country != DEFAULT_COUNTRY:
                candidates = self.resolver.search(track, DEFAULT_COUNTRY)  # not on the local storefront
        except Exception as exc:  # network / parsing
            log.warning("preview search failed for %s: %s", track.id, exc)
        best = pick_best(track, candidates)
        if link is None:
            link = PreviewLink(track_id=track.id, country=country)
            session.add(link)
        link.resolved_at = utcnow()
        if best is None:
            link.preview_url = None
            link.unavailable = True
            session.commit()
            return None
        link.apple_track_id = best.apple_id
        link.preview_url = best.preview_url
        link.artwork_url = best.artwork_url
        link.apple_url = best.apple_url
        link.title = best.title
        link.duration_s = best.duration_s
        link.unavailable = False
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
