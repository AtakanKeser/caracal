"""Sign in with Google and the session tokens that go with it.

The browser gets an ID token from Google Identity Services; the backend verifies it with
Google's tokeninfo endpoint (no client library, no key on our side), then hands back a signed
session token (HS256 JWT) that the client sends as `Authorization: Bearer …`. Anonymous
profiles keep working without any of this; signing in attaches the anonymous profile to the
Google account, or merges it into the account's existing profile.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
import jwt

from caracal.config import Settings, get_settings

GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
TOKENINFO_URL = "https://oauth2.googleapis.com/tokeninfo"
SESSION_TTL_S = 60 * 60 * 24 * 90


class AuthError(Exception):
    pass


@dataclass(slots=True)
class GoogleIdentity:
    sub: str
    email: str | None
    name: str | None
    picture: str | None
    locale: str | None


def google_configured(settings: Settings | None = None) -> bool:
    return bool((settings or get_settings()).google_client_id)


def verify_google_id_token(credential: str, settings: Settings | None = None) -> GoogleIdentity:
    """Validate a Google ID token for our client id and return the identity it carries."""
    s = settings or get_settings()
    if not s.google_client_id:
        raise AuthError("Google sign-in is not configured")
    try:
        r = httpx.get(TOKENINFO_URL, params={"id_token": credential}, timeout=10.0)
    except httpx.HTTPError as exc:
        raise AuthError(f"could not reach Google: {exc}") from exc
    if r.status_code != 200:
        raise AuthError("invalid Google token")
    claims = r.json()
    if claims.get("aud") != s.google_client_id:
        raise AuthError("token was issued for another app")
    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise AuthError("unexpected token issuer")
    try:
        if int(claims.get("exp", "0")) < int(time.time()):
            raise AuthError("token expired")
    except ValueError as exc:
        raise AuthError("malformed token") from exc
    if not claims.get("sub"):
        raise AuthError("token has no subject")
    return GoogleIdentity(
        sub=str(claims["sub"]),
        email=claims.get("email") if claims.get("email_verified") in ("true", True) else None,
        name=claims.get("name"),
        picture=claims.get("picture"),
        locale=claims.get("locale"),
    )


def _session_secret(s: Settings) -> str:
    if s.session_secret:
        return s.session_secret
    # generate once and keep it next to the database so sessions survive restarts
    path = Path(s.data_dir) / "session_secret"
    try:
        if path.exists():
            return path.read_text().strip()
        path.parent.mkdir(parents=True, exist_ok=True)
        secret = secrets.token_urlsafe(48)
        path.write_text(secret)
        return secret
    except OSError:
        return secrets.token_urlsafe(48)  # read-only filesystem: sessions last until restart


def issue_session(profile_id: str, settings: Settings | None = None) -> str:
    s = settings or get_settings()
    now = int(time.time())
    return jwt.encode({"sub": profile_id, "iat": now, "exp": now + SESSION_TTL_S}, _session_secret(s), algorithm="HS256")


def decode_session(token: str, settings: Settings | None = None) -> str | None:
    """Profile id carried by a session token, or None when it is missing / invalid / expired."""
    s = settings or get_settings()
    try:
        claims = jwt.decode(token, _session_secret(s), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    sub = claims.get("sub")
    return str(sub) if sub else None
