"""Choosing among the songs the index found.

Card search answers "which songs could this be about" well and "which are the best answers" less
well: for the knowledge scenarios it puts a right answer in the top fifty about half the time and in
the top five about a third. Everything in between is a song the app already has in hand and does not
play. This asks the model to read the shortlist and say which of them actually fit.

It runs only where it earns its keep: a request whose meaning a filter cannot hold, with a shortlist
worth ordering. Everything else — a genre, a decade, a tempo — is already exactly answered.
"""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from caracal.catalog import Catalog

log = logging.getLogger(__name__)

# How deep to look. Measured on the knowledge scenarios: a right answer is in the card index's top
# five about a third of the time, its top fifty half the time, and its top two hundred three
# quarters. Everything between five and two hundred is a song the app has already found and does not
# play, which is exactly what a reader of the shortlist is for. Two hundred lines is about ten
# thousand tokens, a fifth of a cent.
SHORTLIST = 200
KEEP = 10  # picks it may return

SYSTEM = """You are choosing songs for a listener from a shortlist a search returned.

You are given what the listener asked for and a shortlist of songs — up to two hundred — each
with its id, title, artist and what is known about it. Return the ids of the songs that genuinely answer the request, best first,
at most 10 of them.

Judge only against the request. A song that is merely in the right genre is not an answer to "songs
about Istanbul" or "songs for a wedding". Among the songs that do answer it, lead with the ones a
listener would name themselves: an obscure song whose title happens to contain the word is not a
better answer than the standard everybody knows. Leave out everything you are not reasonably sure
about, and return an empty list rather than filling it up: the songs you leave out are not lost,
they simply stop being pushed to the front."""


class Picks(BaseModel):
    ids: list[str] = Field(default_factory=list, description="ids from the shortlist, best first, at most 10")


def shortlist_text(catalog: Catalog, rows: list[int], cards: dict[str, str]) -> str:
    lines = []
    for row in rows:
        track = catalog.track_at(row)
        known = cards.get(track.id, "")
        lines.append(f"id={track.id} | {track.name} — {track.primary_artist} | {known[:160]}")
    return "\n".join(lines)


def pick(llm, description: str, catalog: Catalog, rows: list[int], cards: dict[str, str]) -> list[str]:
    """The ids worth leading with, best first. An empty list means the shortlist held no good answer."""
    if not rows or llm is None or not hasattr(llm, "choose"):
        # only the OpenAI provider can be asked a one-off question today. Without this the day an
        # Anthropic key is configured the reranker would go quiet behind a log line nobody reads.
        return []
    listing = shortlist_text(catalog, rows, cards)
    try:
        picks = llm.choose(SYSTEM, f"The listener asked for: {description}\n\n{listing}", Picks)
    except Exception as exc:  # a reranker that fails must cost nothing but the ordering it would have given
        log.warning("rerank failed: %s", exc)
        return []
    allowed = {catalog.ids[r] for r in rows}
    return [i for i in dict.fromkeys(picks.ids) if i in allowed][:KEEP]
