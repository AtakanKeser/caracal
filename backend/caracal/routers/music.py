"""Public music configuration and the Apple Music (MusicKit) developer token."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from caracal.config import get_settings
from caracal.music import apple_developer_token, apple_music_configured
from caracal.schemas import AppleTokenOut, MusicConfigOut

router = APIRouter(prefix="/music", tags=["music"])


@router.get("/config", response_model=MusicConfigOut)
def music_config():
    s = get_settings()
    return MusicConfigOut(
        previews="itunes", youtube=True, apple_music=apple_music_configured(s), affiliate_token=s.apple_affiliate_token
    )


@router.get("/apple/developer-token", response_model=AppleTokenOut)
def apple_token():
    if not apple_music_configured():
        raise HTTPException(503, "Apple Music is not configured on this server")
    token, exp = apple_developer_token()
    return AppleTokenOut(token=token, expires_at=exp)
