"""The chat endpoint: interpret a message, update the profile's steering filters, return a queue."""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.orm import Session

from caracal import intent_cache
from caracal.cards import get_card_index
from caracal.catalog import Catalog, Track, fold
from caracal.config import get_settings
from caracal.db import Play, Profile, Recommendation
from caracal.deps import CatalogDep, InterpreterDep, ProfileDep, SessionDep
from caracal.interpreter import Interpreter
from caracal.interpreter.rules import references_earlier
from caracal.interpreter.schema import Intent
from caracal.recommender import describe_filters
from caracal.rerank import SHORTLIST, pick
from caracal.routers.profiles import charge_llm_use, clear_steering, llm_budget_left, make_queue, record_queue
from caracal.schemas import CommandIn, CommandOut, IntentOut, QueueItemOut, QueueOut, TrackOut

log = logging.getLogger(__name__)

router = APIRouter(prefix="/profiles", tags=["command"])


def _provider_label(interpreter: Interpreter, source: str) -> str:
    """What answered this message, for the client's debug line."""
    if source == "cache":
        return "cache"
    if source == "llm":
        return interpreter.provider
    if not interpreter.llm_available:
        return interpreter.provider  # no key configured, or the model is paused after an error
    if source == "rules-fast":
        return "rules (fast path)"
    return "rules (daily budget used)"


@router.post("/{profile_id}/command", response_model=CommandOut)
def command(
    body: CommandIn,
    profile: Profile = ProfileDep,
    session: Session = SessionDep,
    catalog: Catalog = CatalogDep,
    interpreter: Interpreter = InterpreterDep,
):
    budget = llm_budget_left(profile)
    context = conversation_context(catalog, session, profile) if references_earlier(body.message) else ""
    free = interpreter.interpret_free(body.message)  # controls and fully understood requests: before any cache
    if free is not None:
        intent, source = free
    else:
        # a message somebody already asked is answered from the cache: no tokens, no waiting, and it
        # keeps working while the model is paused or the listener's daily budget is spent
        key = intent_cache.key_for(body.message, interpreter.cache_version, context) if interpreter.llm is not None else None
        cached = intent_cache.load(session, key) if key else None
        if cached is not None:
            intent, source = cached, "cache"
        else:
            intent, source = interpreter.interpret_with_source(
                body.message, allow_llm=budget is None or budget > 0, context=context
            )
            if source == "llm" and key:
                intent_cache.store(session, key, intent)
    if source == "llm" and budget is not None:
        charge_llm_use(profile)
        session.commit()
        budget -= 1
    # the whole request in one list: what the listener stated, the preferences the model inferred
    # (marked soft, so they lean the queue instead of narrowing it) and what is to be kept out.
    # Built before the answer is assembled — a filter the client cannot see is a filter nobody can
    # explain, and the queue is steered by all three.
    filters = [f.model_dump() for f in intent.filters]
    mark_inferred(interpreter, body.message, filters)
    filters += [f.model_dump() | {"soft": True} for f in intent.soft]
    filters += [f.model_dump() | {"exclude": True} for f in intent.exclude]
    # a rule this catalog cannot check at all is kept, matches everything, and is said (relax_note):
    # the rebuilt catalog knows no song's explicit flag
    for f in filters:
        feature = str(f.get("feature", ""))
        if not catalog.can_filter(feature) and feature not in intent.unsupported:
            intent.unsupported.append(feature)
    out = IntentOut(
        kind=intent.kind,
        action=intent.action,
        reply=intent.reply,
        filters=filters,
        query=intent.query,
        provider=_provider_label(interpreter, source),
        llm_remaining_today=budget if interpreter.llm is not None else None,
    )
    size = get_settings().queue_size

    if intent.kind == "control" or intent.kind == "chat":
        return CommandOut(intent=out)

    if intent.kind == "reset":
        clear_steering(profile)
        profile.recent_requests = None
        session.commit()
        return CommandOut(intent=out, queue=make_queue(catalog, session, profile, size))

    if intent.kind == "play":
        hits = catalog.search(intent.query or body.message, limit=1)
        if not hits:
            out.reply = f"I couldn't find “{intent.query or body.message}” in my catalog."
            out.kind = "chat"
            return CommandOut(intent=out)
        first = hits[0]
        out.reply = f"Playing “{first.name}” by {first.primary_artist}, then similar tracks."
        # follow with the nearest neighbours of the requested track, one per artist
        # follow-ups: audio similarity, a nudge for popularity, and a strong preference for
        # tracks that share a genre family (pure audio neighbours cross languages too freely)
        i = catalog.id_to_idx[first.id]
        score = catalog.similarity(catalog.X[i]) + 0.15 * catalog.pop_norm
        bonus = follow_up_bonus(catalog, i)
        if bonus is not None:
            score = score + bonus
        # without audio (the rebuilt catalog), the artists its listeners play beside this one's
        near = catalog.colisten({int(catalog.artist_codes[i]): 1.0})
        if near is not None:
            score = score + near
        played_with = catalog.similar_songs({i: 1.0})  # the songs played in the same sessions, first
        if played_with is not None:
            score = score + 2.0 * played_with
        follows = f"sounds like “{first.name}”" if catalog.X.shape[1] else f"often played with “{first.name}”"
        score[i] = -np.inf
        order = np.argsort(-score)[: size * 10]
        items = [QueueItemOut(track=TrackOut(**first.to_dict()), reason="you asked for it")]
        seen = {int(catalog.artist_codes[i])}
        for j in order:
            code = int(catalog.artist_codes[j])
            if code in seen:
                continue
            seen.add(code)
            items.append(QueueItemOut(track=TrackOut(**catalog.track_at(int(j)).to_dict()), reason=follows))
            if len(items) >= size:
                break
        label = f"{first.name} · {first.primary_artist}"
        log = record_queue(
            session,
            profile.id,
            [(it.track.id, None, it.reason, False) for it in items],
            source="play",
            label=label,
            dropped=None,
            catalog_size=catalog.size,
        )
        for item, rec_id in zip(items, log.ids, strict=True):
            item.recommendation_id = rec_id
        queue = QueueOut(
            items=items,
            queue_id=log.queue_id,
            label=label,
            filters=[],
            relaxed=False,
            pool_size=len(order),
            cold_start=False,
        )
        return CommandOut(intent=out, queue=queue)

    # recommend
    profile.active_filters = filters or None
    profile.active_label = request_label(filters, intent.description)
    profile.active_text = card_hits(catalog, interpreter, card_query(interpreter, intent, body.message, source))
    profile.active_seeds = resolve_seeds(catalog, intent.seeds) or None
    profile.active_picks = best_of_shortlist(catalog, interpreter, intent, profile.active_text, filters) or None
    remembered = profile.active_label or intent.description or body.message[:80]
    profile.recent_requests = ((profile.recent_requests or []) + [remembered])[-RECENT_REQUESTS:]
    session.commit()
    queue = make_queue(catalog, session, profile, size, source="command")
    note = relax_note(queue.dropped, len(queue.items), size, intent.unsupported)
    if note:  # the listener's rules stay in force; what gave way is said, not hidden
        out.reply = f"{out.reply} {note}".strip()
    return CommandOut(intent=out, queue=queue)


def follow_up_bonus(catalog: Catalog, i: int) -> np.ndarray | None:
    """How much each track gains for sharing a genre family with the song the listener asked to play.

    Rarer families say more about a song ("turkish" beats "pop"), so each family counts by one over
    the square root of how many songs carry it. A track in none of the song's families is pushed back.
    Every tier takes part, each at its weight: a track known only by a guess gains less, and gets back
    less of the push-back, than one whose genre is sourced. The seed's own best tier scales the whole
    term, because the family shares cancel its weight out, and a song known only by one weak guess
    would otherwise lead its follow-ups with the full force of a sourced family. None when the song
    carries no family at any tier.
    """
    seed = {f: c for f, c in catalog.lean_families_at(i).items() if f in catalog.family_masks}
    if not seed:
        return None
    weights = {f: c / np.sqrt(float(catalog.family_counts[f]) + 1.0) for f, c in seed.items()}
    total = sum(weights.values()) or 1.0
    shared = np.zeros(catalog.size, dtype="float32")
    for fam, w in weights.items():
        shared += catalog.family_lean(fam) * (w / total)
    known = catalog.lean_known
    raw = -0.5 * (1 - known) + np.where(shared > 0, 0.4 * known + 0.8 * shared, -0.5 * known)
    return max(seed.values()) * raw


def mark_inferred(interpreter: Interpreter, message: str, filters: list[dict[str, Any]]) -> None:
    """Mark a genre the listener never named as soft, so it leans the queue instead of ruling it.

    Asked for something the filter language has no word for, the model still has to answer in
    filters, and what comes back is a guess: "ayrılık şarkıları" became `genre = chill / lo-fi`,
    "yağmur hakkında şarkılar" became `genre = world`. Applied as conditions those hide the songs
    that were asked for. A genre the listener did name — "türkçe rap" — stays a condition.
    """
    named = set(interpreter.rules._find_genres(interpreter.rules.normalise(message)))
    low = fold(message)
    for f in filters:
        if str(f.get("feature")) in ("genre", "family"):
            value = str(f.get("value", ""))
            f["soft"] = value not in named and fold(value) not in low


TEXT_HITS = 1000  # how many card matches to carry with the request; a queue refill reuses them


def resolve_seeds(catalog: Catalog, seeds: list[str], per_seed: int = 2) -> list[str]:
    """Turn the songs a plan named into catalog ids, dropping the ones that are not there.

    A model asked for "Eurovision winners" will name songs it believes in; some of them the catalog
    has and some it does not, and a title that finds nothing is simply left out rather than guessed
    at. At most one recording of each: asked for the Thriller album, the catalog offers Billie Jean
    three times over, and a queue of remixes of the same song is not what was asked for.
    """
    found: list[str] = []
    titles: set[str] = set()
    for name in seeds[:8]:
        for track in catalog.search(name, per_seed):
            title = fold(track.name).split(" - ")[0].strip()
            if track.id in found or title in titles:
                continue
            titles.add(title)
            found.append(track.id)
            break
    return found


def request_label(filters: list[dict[str, Any]], description: str) -> str | None:
    """What to show above the queue. Conditions when there are any, the description when there are
    not: "songs about Istanbul" is what was asked for, and "anything" is what the filter language
    has to say about it."""
    stated = [f for f in filters if not f.get("soft")]
    if stated:
        return describe_filters(stated)
    return description.strip()[:200] or None


RECENT_PLAYS = 3
RECENT_REQUESTS = 4  # the current one and the three before it


def conversation_context(catalog: Catalog, session: Session, profile: Profile) -> str:
    """What the listener is in the middle of, in a few lines the model can read.

    "aynısı ama daha hareketli" needs something to be the same as, and "bunun gibi" needs something
    to be like. What goes in is the request steering the queue and the songs just played — never who
    the listener is. It is part of the cache key, so two listeners in the same place share an answer
    and neither sees anything of the other.
    """
    lines: list[str] = []
    earlier = (profile.recent_requests or [])[:-1][-2:]
    if earlier:
        lines.append("Earlier requests, oldest first: " + "; ".join(earlier))
    if profile.active_label:
        lines.append(f"Current request: {profile.active_label}")
    described = (profile.active_text or {}).get("query")
    if described:
        lines.append(f"Described as: {described}")
    rows = session.execute(
        select(Play.track_id).where(Play.profile_id == profile.id).order_by(Play.started_at.desc()).limit(RECENT_PLAYS)
    ).scalars()
    played = [catalog.track_at(catalog.id_to_idx[t]) for t in rows if t in catalog.id_to_idx]
    asked = asked_to_play(catalog, session, profile)
    if asked and all(t.id != asked.id for t in played):
        lines.append(f"Asked to play just now: {asked.name} by {asked.primary_artist}")
    if played:
        lines.append("Just played: " + "; ".join(f"{t.name} by {t.primary_artist}" for t in played))
    return "\n".join(lines)


def asked_to_play(catalog: Catalog, session: Session, profile: Profile) -> Track | None:
    """The song the listener's current queue was started from, when they asked for it by name.

    "Tarkan Şımarık çal" and then "buna benzer şeyler çal": the second message points at a song the
    player may not have reported yet — a play is logged when the sound starts, and a listener can type
    faster than a preview loads — so the conversation had nothing for "buna" to mean. Only while that
    queue is still the latest one: once a request or a refill has replaced it, it is not "this" any more.
    """
    latest = session.execute(
        select(Recommendation.queue_id, Recommendation.source)
        .where(Recommendation.profile_id == profile.id)
        .order_by(Recommendation.id.desc())
        .limit(1)
    ).first()
    if latest is None or latest.source != "play":
        return None
    first = session.execute(
        select(Recommendation.track_id).where(Recommendation.queue_id == latest.queue_id, Recommendation.position == 0)
    ).scalar()
    return catalog.get(first) if first else None


def best_of_shortlist(
    catalog: Catalog, interpreter: Interpreter, intent: Intent, hits: dict | None, filters: list[dict[str, Any]]
) -> list[str]:
    """Ask the model which of the songs the index found actually answer the request.

    Only for requests whose meaning a filter cannot hold: a genre or a decade is already exactly
    answered, and there would be nothing for a reader to add. The shortlist is what the cards
    matched, narrowed to what the listener's conditions allow, so the model is never choosing
    between songs the request already ruled out.
    """
    if not intent.description.strip() or not hits or interpreter.llm is None:
        return []
    if intent.seeds:
        return []  # the request named its own answers; there is nothing to choose between
    allowed = catalog.filter_mask([f for f in filters if not f.get("soft")])
    rows = [catalog.id_to_idx[t] for t in hits["ids"] if t in catalog.id_to_idx]
    rows = [r for r in rows if allowed[r]][:SHORTLIST]
    index = get_card_index(get_settings().data_dir, catalog)
    cards = index.cards_for([catalog.ids[r] for r in rows]) if index else {}
    return pick(interpreter.llm, intent.description, catalog, rows, cards)


def card_query(interpreter: Interpreter, intent: Intent, message: str, source: str) -> str:
    """What to match the cards against, or "" when the cards have nothing to add.

    The plan's own description when there is one: it says what no filter can and it is written in
    English, which is the language the cards are in. When the model wrote none, it was told to leave
    it empty for requests that are purely about how the music sounds, and a card search on "170 bpm"
    would only add noise. Without the model at all, the listener's own words stand in — but only
    when the rules could not read them, since a request they read completely is already filters.
    """
    if intent.description.strip():
        return intent.description.strip()
    if source == "llm" or source == "cache":
        return ""
    return message if interpreter.rules.unexplained(message) else ""


def card_hits(catalog: Catalog, interpreter: Interpreter, message: str) -> dict | None:
    """What the card index makes of the listener's own words, kept with the request.

    Filters can only match values; this is the half that can match meaning ("düğün için", "İstanbul
    hakkında"). It is asked only when the message says something the filters cannot: a request the
    rules read completely ("sad 90s rock") is already fully expressed as filters, and card
    similarity would only rank the pool by which titles happen to share words with the sentence.
    Without an index, or when the index fails, the request simply has no semantic half.
    """
    if not message.strip():
        return None
    index = get_card_index(get_settings().data_dir, catalog)
    if index is None:
        return None
    try:
        hits = index.search(message, TEXT_HITS)
    except Exception as exc:  # a missing model file or a slow load must not cost the listener a queue
        log.warning("card search failed: %s", exc)
        return None
    return {
        "query": message[:200],
        "ids": [str(catalog.ids[row]) for row, _ in hits],
        "scores": [round(score, 4) for _, score in hits],
    }


SOFT_WORDS = {
    "valence": "mood",
    "energy": "energy",
    "danceability": "danceability",
    "acousticness": "acoustic feel",
    "instrumentalness": "instrumental feel",
    "speechiness": "vocals",
    "liveness": "live feel",
    "loudness": "loudness",
    "tempo": "tempo",
    "popularity": "popularity",
    "duration_ms": "length",
}


def relax_note(dropped: list[str], n_items: int, size: int, unsupported: list[str] | None = None) -> str | None:
    """One honest sentence about what the queue could not do: hard rules (genre, artist, year, clean)
    are never dropped, so the only things that can give way are soft mood rules, replays of recent
    tracks, the queue length — and anything the catalog has no way to check at all."""
    parts: list[str] = []
    if unsupported:
        parts.append(f"I have no way to filter by {', '.join(dict.fromkeys(unsupported))}")
    soft = [SOFT_WORDS.get(d, d) for d in dropped if d != "recent"]
    if soft:
        parts.append(f"I loosened {', '.join(soft)} to find enough songs")
    if "recent" in dropped:
        parts.append("some of these you heard recently")
    if 0 < n_items < size:
        parts.append(f"only {n_items} match" if n_items > 1 else "only one matches")
    elif n_items == 0:
        parts.append("nothing in the catalog matches all of that")
    if not parts:
        return None
    return "(" + "; ".join(parts) + ".)"
