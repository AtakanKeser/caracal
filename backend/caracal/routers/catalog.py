"""Read-only catalog endpoints, the clip passthrough, and YouTube video resolution."""

from __future__ import annotations

from typing import Annotated

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from caracal.catalog import Catalog
from caracal.deps import CatalogDep, PreviewDep, SessionDep, VideoDep
from caracal.previews import PERISHABLE, PreviewService, PreviewUnavailableNow
from caracal.schemas import FamilyOut, PreviewOut, TrackOut, UnplayableIn, VideoOut
from caracal.youtube import VideoService

router = APIRouter(prefix="/catalog", tags=["catalog"])


@router.get("/families", response_model=list[FamilyOut])
def families(catalog: Catalog = CatalogDep) -> list[FamilyOut]:
    out = [FamilyOut(name=f, count=catalog.family_counts[f]) for f in catalog.family_masks]
    out.sort(key=lambda x: -x.count)
    return out


@router.get("/search", response_model=list[TrackOut])
def search(
    q: str = Query(min_length=1, max_length=120), limit: int = Query(default=10, ge=1, le=30), catalog: Catalog = CatalogDep
):
    return [TrackOut(**t.to_dict()) for t in catalog.search(q, limit)]


MAX_TRACKS_PER_LOOKUP = 50


@router.get("/tracks", response_model=list[TrackOut])
def tracks(ids: Annotated[list[str] | None, Query()] = None, catalog: Catalog = CatalogDep):
    """Several tracks by id, in the order asked, each once. Ids the catalog no longer has are left out, not an error."""
    ids = ids or []
    if len(ids) > MAX_TRACKS_PER_LOOKUP:
        raise HTTPException(422, f"at most {MAX_TRACKS_PER_LOOKUP} ids")
    return [TrackOut(**t.to_dict()) for tid in dict.fromkeys(ids) if (t := catalog.get(tid)) is not None]


@router.get("/tracks/{track_id}", response_model=TrackOut)
def track(track_id: str, catalog: Catalog = CatalogDep):
    t = catalog.get(track_id)
    if t is None:
        raise HTTPException(404, "track not found")
    return TrackOut(**t.to_dict())


@router.get("/tracks/{track_id}/video", response_model=VideoOut)
def video(track_id: str, catalog: Catalog = CatalogDep, videos: VideoService = VideoDep, session: Session = SessionDep):
    t = catalog.get(track_id)
    if t is None:
        raise HTTPException(404, "track not found")
    link = videos.resolve(t, session)
    if link is None or not link.video_id:
        raise HTTPException(404, "no playable video found for this track")
    return VideoOut(track_id=t.id, video_id=link.video_id, title=link.title, source=link.source, duration_s=link.duration_s)


@router.post("/tracks/{track_id}/video/unplayable", response_model=VideoOut)
def unplayable(
    track_id: str,
    body: UnplayableIn,
    catalog: Catalog = CatalogDep,
    videos: VideoService = VideoDep,
    session: Session = SessionDep,
):
    t = catalog.get(track_id)
    if t is None:
        raise HTTPException(404, "track not found")
    link = videos.report_unplayable(t, body.video_id, session)
    if link is None or not link.video_id:
        raise HTTPException(404, "no alternative video found")
    return VideoOut(track_id=t.id, video_id=link.video_id, title=link.title, source=link.source, duration_s=link.duration_s)


def clip_url(request: Request, track_id: str, link) -> str:
    """Where the browser should fetch the clip.

    Apple's URLs are handed out as they are: they keep serving for months and every browser plays
    them. Deezer's are handed out as a path on this server instead. Two reasons, both measured: the
    signed URL expires within about fifteen minutes, so a listener who leaves a queue open would
    reach a dead clip; and a media element in a browser with a content blocker can fail to load
    dzcdn.net at all — the same bytes, fetched and handed to the player as a blob, play fine, so the
    clip is not the problem, the direct request is.
    """
    if link.provider not in PERISHABLE:
        return link.preview_url
    base = str(request.base_url).rstrip("/")
    return f"{base}/catalog/tracks/{track_id}/clip?country={link.country}"


@router.get("/tracks/{track_id}/clip")
def clip(
    request: Request,
    track_id: str,
    country: str = Query(default="us", min_length=2, max_length=2),
    catalog: Catalog = CatalogDep,
    previews: PreviewService = PreviewDep,
    session: Session = SessionDep,
):
    """The 30-second clip itself, passed through from the provider.

    Range requests are forwarded, because that is how a media element asks for audio.
    """
    t = catalog.get(track_id)
    if t is None:
        raise HTTPException(404, "track not found")
    try:
        link = previews.resolve(t, country.lower(), session)
    except PreviewUnavailableNow:
        raise HTTPException(503, "preview providers are rate limited, retry shortly", headers={"Retry-After": "5"}) from None
    if link is None or not link.preview_url:
        raise HTTPException(404, "no preview available for this track")

    headers = {}
    if (rng := request.headers.get("range")) is not None:
        headers["Range"] = rng
    client = httpx.Client(timeout=20.0, follow_redirects=True)
    try:
        upstream = client.send(client.build_request("GET", link.preview_url, headers=headers), stream=True)
    except httpx.HTTPError as exc:
        client.close()
        raise HTTPException(502, "the clip could not be fetched") from exc
    if upstream.status_code >= 400:
        upstream.close()
        client.close()
        raise HTTPException(404, "the clip is no longer available")

    passed = {
        k: v
        for k, v in upstream.headers.items()
        if k.lower() in ("content-type", "content-length", "content-range", "accept-ranges")
    }
    passed.setdefault("accept-ranges", "bytes")
    passed["cache-control"] = "private, max-age=300"  # as long as the link behind it is good for

    def body():
        try:
            yield from upstream.iter_bytes()
        finally:
            upstream.close()
            client.close()

    return StreamingResponse(body(), status_code=upstream.status_code, headers=passed)


@router.get("/tracks/{track_id}/preview", response_model=PreviewOut)
def preview(
    request: Request,
    track_id: str,
    country: str = Query(default="us", min_length=2, max_length=2),
    catalog: Catalog = CatalogDep,
    previews: PreviewService = PreviewDep,
    session: Session = SessionDep,
):
    """30-second clip, artwork and Apple Music id for the track on the given storefront."""
    t = catalog.get(track_id)
    if t is None:
        raise HTTPException(404, "track not found")
    try:
        link = previews.resolve(t, country.lower(), session)
    except PreviewUnavailableNow:
        raise HTTPException(503, "preview providers are rate limited, retry shortly", headers={"Retry-After": "5"}) from None
    if link is None or not link.preview_url:
        raise HTTPException(404, "no preview available for this track")
    return PreviewOut(
        track_id=t.id,
        country=link.country,
        provider=link.provider,
        link_url=link.link_url,
        apple_track_id=link.apple_track_id,
        preview_url=clip_url(request, t.id, link),
        artwork_url=link.artwork_url,
        apple_url=link.apple_url,
        title=link.title,
        duration_s=link.duration_s,
    )
