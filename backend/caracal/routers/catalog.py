"""Read-only catalog endpoints, preview lookup and YouTube video resolution."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy.orm import Session

from caracal.catalog import Catalog
from caracal.deps import CatalogDep, PreviewDep, SessionDep, VideoDep
from caracal.previews import PreviewService, PreviewUnavailableNow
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
    link = videos.resolve(t, session, known=catalog.video_candidates(t.id))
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
    link = videos.report_unplayable(t, body.video_id, session, known=catalog.video_candidates(t.id))
    if link is None or not link.video_id:
        raise HTTPException(404, "no alternative video found")
    return VideoOut(track_id=t.id, video_id=link.video_id, title=link.title, source=link.source, duration_s=link.duration_s)


@router.get("/tracks/{track_id}/preview", response_model=PreviewOut)
def preview(
    track_id: str,
    country: str = Query(default="us", min_length=2, max_length=2),
    catalog: Catalog = CatalogDep,
    previews: PreviewService = PreviewDep,
    session: Session = SessionDep,
):
    """30-second clip, artwork and Apple Music id for the track on the given storefront.

    The clip URL is Apple's own and the listener's browser streams it from there. It is never
    relayed: Apple's terms let a preview be "streamed only, and not downloaded, saved, cached", and
    the relay that used to sit here fetched the bytes for whoever asked, from either store.
    """
    t = catalog.get(track_id)
    if t is None:
        raise HTTPException(404, "track not found")
    try:
        link = previews.resolve(t, country.lower(), session, known=catalog.apple_song(t.id))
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
        preview_url=link.preview_url,
        artwork_url=link.artwork_url,
        apple_url=link.apple_url,
        title=link.title,
        duration_s=link.duration_s,
    )
