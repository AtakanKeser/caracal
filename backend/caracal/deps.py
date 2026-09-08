"""FastAPI dependencies wiring the singletons together."""

from __future__ import annotations

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from caracal.catalog import Catalog, get_catalog
from caracal.db import Profile, get_session
from caracal.interpreter import Interpreter
from caracal.previews import PreviewService, get_preview_service
from caracal.youtube import VideoService, get_video_service

SessionDep = Depends(get_session)
_interpreter: Interpreter | None = None


def get_interpreter() -> Interpreter:
    global _interpreter
    if _interpreter is None:
        _interpreter = Interpreter(families=get_catalog().families)
    return _interpreter


def set_interpreter(i: Interpreter | None) -> None:
    global _interpreter
    _interpreter = i


def catalog_dep() -> Catalog:
    return get_catalog()


def video_dep() -> VideoService:
    return get_video_service()


def interpreter_dep() -> Interpreter:
    return get_interpreter()


def preview_dep() -> PreviewService:
    return get_preview_service()


def profile_dep(profile_id: str, session: Session = SessionDep) -> Profile:
    profile = session.get(Profile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="profile not found")
    return profile


CatalogDep = Depends(catalog_dep)
VideoDep = Depends(video_dep)
InterpreterDep = Depends(interpreter_dep)
PreviewDep = Depends(preview_dep)
ProfileDep = Depends(profile_dep)
