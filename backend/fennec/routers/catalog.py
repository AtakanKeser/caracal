"""Read-only catalog endpoints plus YouTube video resolution."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy.orm import Session

from fennec.catalog import Catalog
from fennec.deps import CatalogDep, SessionDep, VideoDep
from fennec.schemas import FamilyOut, TrackOut, UnplayableIn, VideoOut
from fennec.youtube import VideoService

router = APIRouter(prefix="/catalog", tags=["catalog"])


@router.get("/families", response_model=list[FamilyOut])
def families(catalog: Catalog = CatalogDep) -> list[FamilyOut]:
    out = [FamilyOut(name=f, count=int(m.sum())) for f, m in catalog.family_masks.items()]
    out.sort(key=lambda x: -x.count)
    return out


@router.get("/search", response_model=list[TrackOut])
def search(
    q: str = Query(min_length=1, max_length=120), limit: int = Query(default=10, ge=1, le=30), catalog: Catalog = CatalogDep
):
    return [TrackOut(**t.to_dict()) for t in catalog.search(q, limit)]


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
