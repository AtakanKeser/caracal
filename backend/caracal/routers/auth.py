"""Google sign-in: link or merge the anonymous profile, issue a session, report who is signed in."""

from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from caracal import auth as authlib
from caracal.config import get_settings
from caracal.db import Feedback, Play, Profile
from caracal.deps import SessionDep
from caracal.routers.profiles import profile_out
from caracal.schemas import AuthConfigOut, GoogleSignInIn, ProfileOut, SessionOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/config", response_model=AuthConfigOut)
def auth_config():
    return AuthConfigOut(google_client_id=get_settings().google_client_id)


def _merge_profiles(session: Session, source: Profile, target: Profile) -> None:
    """Move an anonymous profile's history into the signed-in account and drop the anonymous row."""
    if source.id == target.id:
        return
    session.execute(update(Feedback).where(Feedback.profile_id == source.id).values(profile_id=target.id))
    session.execute(update(Play).where(Play.profile_id == source.id).values(profile_id=target.id))
    if target.onboarding is None and source.onboarding is not None:
        target.onboarding = source.onboarding
    if not target.locale and source.locale:
        target.locale = source.locale
    session.delete(source)


@router.post("/google", response_model=SessionOut)
def google_sign_in(body: GoogleSignInIn, session: Session = SessionDep):
    try:
        identity = authlib.verify_google_id_token(body.credential)
    except authlib.AuthError as exc:
        raise HTTPException(401, str(exc)) from None

    account = session.execute(select(Profile).where(Profile.google_sub == identity.sub)).scalar_one_or_none()
    anonymous = session.get(Profile, body.profile_id) if body.profile_id else None
    if anonymous is not None and anonymous.google_sub and anonymous.google_sub != identity.sub:
        anonymous = None  # never merge someone else's account into this one

    if account is None:
        if anonymous is not None:
            account = anonymous  # first sign-in: the profile you were already using becomes the account
        else:
            account = Profile(name=identity.name or "Listener", locale=identity.locale)
            session.add(account)
        account.google_sub = identity.sub
    elif anonymous is not None and anonymous.id != account.id:
        _merge_profiles(session, anonymous, account)

    if identity.name and (account.name in ("Listener", "") or account.name is None):
        account.name = identity.name[:80]
    account.email = identity.email
    account.avatar_url = identity.picture
    session.commit()
    session.refresh(account)
    return SessionOut(token=authlib.issue_session(account.id), profile=profile_out(account, session))


@router.get("/me", response_model=ProfileOut)
def me(authorization: str | None = Header(default=None), session: Session = SessionDep):
    token = authorization.removeprefix("Bearer ").strip() if authorization else ""
    profile_id = authlib.decode_session(token) if token else None
    profile = session.get(Profile, profile_id) if profile_id else None
    if profile is None:
        raise HTTPException(401, "not signed in")
    return profile_out(profile, session)
