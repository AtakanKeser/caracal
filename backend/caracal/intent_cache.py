"""Persistent memo of parsed chat commands.

The interpreter turns a message into an Intent from nothing but the message text and a static
system prompt, so one answer can be stored once and reused for every listener who types the same
thing. A hit costs no tokens, returns in about a millisecond, and still works while the model is
paused for a quota or network problem.

Only a hash of the normalised message is stored, never the sentence somebody typed.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta

from pydantic import ValidationError
from sqlalchemy.orm import Session

from caracal.catalog import fold
from caracal.db import IntentCache, as_utc, utcnow
from caracal.interpreter.schema import Intent

TTL_DAYS = 90  # a parse the model got wrong should not haunt the cache forever


def normalise(text: str) -> str:
    """Fold case, accents, Turkish dotted/dotless i, repeated spaces and trailing punctuation,
    so "Bana Türkçe Pop Aç!!" and "bana turkce pop ac" share one entry."""
    return re.sub(r"\s+", " ", fold(text)).strip().strip(" .!?…,;")


def key_for(text: str, version: str, context: str = "") -> str:
    """Cache key for a message under one prompt/model version, in one conversational context.

    "daha sakin" means a different thing after a metal request than after a jazz one, so the context
    is part of the key. It is what the listener just asked for and what is playing — never who they
    are — and only the hash of it is kept, so two listeners in the same place share the answer.
    """
    return hashlib.sha256(f"{version}\n{normalise(context)}\n{normalise(text)}".encode()).hexdigest()


def load(session: Session, key: str) -> Intent | None:
    """The stored intent for `key`, or None when it is missing, expired or no longer parseable."""
    row = session.get(IntentCache, key)
    if row is None:
        return None
    if as_utc(row.created_at) < utcnow() - timedelta(days=TTL_DAYS):
        session.delete(row)
        session.commit()
        return None
    try:
        intent = Intent.model_validate(row.intent)
    except ValidationError:  # the schema moved on since this entry was written
        session.delete(row)
        session.commit()
        return None
    row.hits += 1
    row.last_hit_at = utcnow()
    session.commit()
    return intent


def store(session: Session, key: str, intent: Intent) -> None:
    # `unsupported` is left out of the model-facing serialisation on purpose — the model never
    # writes it — but it is part of what was understood, and the listener who asks the same thing
    # tomorrow deserves the same admission that a condition could not be applied.
    payload = intent.model_dump(mode="json") | {"unsupported": list(intent.unsupported)}
    session.merge(IntentCache(key=key, intent=payload, hits=0, last_hit_at=utcnow()))
    session.commit()
