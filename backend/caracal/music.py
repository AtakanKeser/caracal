"""Apple Music (MusicKit) developer tokens and the public music configuration.

Full-length playback is done in the browser or app by MusicKit with the listener's own
Apple Music subscription. MusicKit needs a developer token: an ES256 JWT signed with the
private key Apple issues to a developer account. Nothing here is required for the free
tier; when the keys are absent the API simply reports Apple Music as not configured.
"""

from __future__ import annotations

import time
from pathlib import Path

from caracal.config import Settings, get_settings

TOKEN_TTL_S = 60 * 60 * 24 * 150  # Apple allows up to 6 months; refresh well before that
_cache: dict[str, object] = {}


def apple_music_configured(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.apple_team_id and s.apple_musickit_key_id and _private_key(s))


def _private_key(s: Settings) -> str | None:
    if s.apple_musickit_private_key:
        return s.apple_musickit_private_key.replace("\\n", "\n")
    if s.apple_musickit_private_key_path:
        p = Path(s.apple_musickit_private_key_path)
        if p.exists():
            return p.read_text()
    return None


def apple_developer_token(settings: Settings | None = None) -> tuple[str, int]:
    """Return (token, expires_at_epoch). Cached until an hour before expiry."""
    s = settings or get_settings()
    if not apple_music_configured(s):
        raise RuntimeError("Apple Music is not configured")
    now = int(time.time())
    cached_exp = _cache.get("exp")
    if isinstance(cached_exp, int) and cached_exp - now > 3600 and isinstance(_cache.get("token"), str):
        return str(_cache["token"]), cached_exp

    import jwt  # PyJWT with the cryptography backend

    exp = now + TOKEN_TTL_S
    token = jwt.encode(
        {"iss": s.apple_team_id, "iat": now, "exp": exp},
        _private_key(s),
        algorithm="ES256",
        headers={"kid": s.apple_musickit_key_id, "alg": "ES256"},
    )
    _cache["token"], _cache["exp"] = token, exp
    return token, exp


def reset_token_cache() -> None:
    _cache.clear()
