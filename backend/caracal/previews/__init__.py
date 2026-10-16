"""30-second previews, artwork and store identifiers for the free tier.

One public, key-less provider: the iTunes Search API — preview clip (m4a), artwork, the Apple
Music catalog id (the same id MusicKit uses for full playback) and a store link that can carry an
affiliate token. Storefront-aware. Rate limited to roughly 20 requests a minute per IP.

What a preview may be used for is Apple's to say, and it says it narrowly
(https://performance-partners.apple.com/search-api): promotional content exists to promote the
store content it belongs to, a preview is "streamed only, and not downloaded, saved, cached",
and it is "not used for independent entertainment value apart from its promotional purpose". So
the listener's browser streams a clip straight from Apple; it never passes through this server and
nothing here may fetch one. This docstring used to say previews "may be played anywhere, including
in the background on phones". That was an assumption, and it was wrong. How the free tier uses
them — a queue that moves on by itself — is still open against that last clause.

Deezer used to stand in when iTunes was rate limited or had no match, and in practice it was the
main source: 176,923 cached links against 3,271. Its developer terms allow only "a strictly
non-commercial purpose", forbid any revenue or data derived from the service, and its signed clip
URLs had to be relayed through this server to play at all
(https://developers.deezer.com/termsofuse). The resolver and the relay are removed. The rows it
left are quarantined: never served, replaced whole when iTunes finds the song, and purged by
scripts/purge_unlicensed.py.

Results are cached per track and storefront; a temporary rate-limit failure is never cached as
"unavailable". A track whose Apple song id MusicBrainz names (scripts/map_record_links.py) is looked
up by that id first, one exact answer instead of a search by name; the answer is scored like any
other, so a wrong link cannot play the wrong song.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from caracal.catalog import Track
from caracal.db import PreviewLink, TrackFact, utcnow
from caracal.youtube import clean_name

log = logging.getLogger("caracal.previews")

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
ITUNES_LOOKUP_URL = "https://itunes.apple.com/lookup"
# Providers whose cached rows are never handed out again; see the module docstring.
QUARANTINED = frozenset({"deezer"})
MIN_SCORE = 1.0
BAD_WORDS = ("karaoke", "tribute", "cover", "instrumental", "made famous", "in the style of", "8d", "sped up", "slowed")
DEFAULT_COUNTRY = "us"


class RateLimited(Exception):
    """The provider asked us to slow down; the track is not unavailable, just not resolvable now."""


class PreviewUnavailableNow(Exception):
    """Every provider is rate limited or unreachable at the moment."""


@dataclass(slots=True)
class PreviewCandidate:
    provider: str  # itunes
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
        return self._read(
            ITUNES_SEARCH_URL, {"term": term, "entity": "song", "media": "music", "limit": limit, "country": country}
        )

    def lookup(self, song_id: int, country: str) -> list[PreviewCandidate]:
        """The song with this Apple id on this storefront, if it is sold there."""
        return self._read(ITUNES_LOOKUP_URL, {"id": song_id, "entity": "song", "country": country})

    def _read(self, url: str, params: dict) -> list[PreviewCandidate]:
        r = self.http.get(url, params=params)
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


class PreviewService:
    def __init__(self, resolvers: list | None = None):
        self.resolvers = resolvers if resolvers is not None else [ItunesResolver()]

    @property
    def active(self) -> str:
        return ",".join(r.name for r in self.resolvers)

    def _candidates(self, track: Track, country: str, known: int | None = None) -> tuple[list[PreviewCandidate], bool]:
        """All candidates from providers in order; the flag says whether any provider was rate limited."""
        found: list[PreviewCandidate] = []
        limited = False
        for r in self.resolvers:
            try:
                if known and hasattr(r, "lookup"):  # the id MusicBrainz names: one exact answer
                    cands = r.lookup(known, country) or (r.lookup(known, DEFAULT_COUNTRY) if country != DEFAULT_COUNTRY else [])
                    if pick_best(track, cands) is not None:
                        found.extend(cands)
                        break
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

    def resolve(
        self, track: Track, country: str, session: Session, force: bool = False, known: int | None = None
    ) -> PreviewLink | None:
        country = (country or DEFAULT_COUNTRY).lower()[:2]
        link = session.get(PreviewLink, (track.id, country))
        # a quarantined row is neither an answer nor a reason not to look: it is asked again
        if link and not force and link.provider not in QUARANTINED:
            if link.preview_url:
                return link
            if link.unavailable and (utcnow() - link.resolved_at.replace(tzinfo=utcnow().tzinfo)).days < 7:
                return None
        candidates, limited = self._candidates(track, country, known)
        best = pick_best(track, candidates)
        if best is None and limited:
            raise PreviewUnavailableNow(track.id)  # do not poison the cache with a temporary failure
        if link is None:
            link = PreviewLink(track_id=track.id, country=country)
            session.add(link)
        link.resolved_at = utcnow()
        if best is None:
            # every field, not just the clip: a row Deezer filled must not keep its cover and its
            # store link under "unavailable"
            link.provider = link.apple_track_id = link.preview_url = link.artwork_url = None
            link.link_url = link.apple_url = link.title = link.duration_s = None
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
