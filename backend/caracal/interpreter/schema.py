"""The intent contract shared by every interpreter provider and the API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Op = Literal["<", "<=", ">", ">=", "=", "between"]


class Filter(BaseModel):
    """One rule over the catalog.

    feature: genre | artist | year | popularity | explicit | danceability | energy | valence |
             acousticness | instrumentalness | speechiness | liveness | loudness | tempo
    """

    feature: str
    op: Op = "="
    value: float | int | str | bool | list[float] | None = None


class Intent(BaseModel):
    """What one message asked for.

    Two halves, because a request has two. `filters` are conditions the catalog can check and the
    listener stated — a genre, a decade, no explicit lyrics — and they are never quietly dropped.
    `description` is everything a filter cannot hold: what the songs should be about, when they fit,
    what they should feel like. It is matched against the songs' cards, so it is written in English
    whatever the listener spoke, because that is the language the cards are in.
    """

    kind: Literal["recommend", "play", "control", "reset", "chat"] = Field(
        description=(
            "recommend: build a queue; play: a specific song/artist the user named; "
            "control: player action; reset: clear filters and go back to the user's taste; "
            "chat: greetings and questions with no music request in them (answer in reply)"
        )
    )
    filters: list[Filter] = Field(
        default_factory=list,
        description="conditions the user stated and the catalog can check. Leave empty rather than inventing one.",
    )
    soft: list[Filter] = Field(
        default_factory=list,
        description=(
            "preferences you inferred rather than heard: a genre that would suit a mood, a tempo that "
            "would suit an activity. These lean the queue; they never rule anything out."
        ),
    )
    description: str = Field(
        default="",
        description=(
            "for kind=recommend: one English sentence describing the songs being asked for — what they "
            "are about, the occasion, the feeling. Always English, even when the user wrote in another "
            "language. Empty only when the request is purely about measurable features."
        ),
    )
    seeds: list[str] = Field(
        default_factory=list,
        description=(
            "songs to start from, as '<title> <artist>' each. Fill this whenever the request points at "
            "particular songs rather than a kind of song: 'like X', an album, a setlist, an artist's "
            "best known, the winners of something, the songs from a film. Name the ones you are sure "
            "of — three is plenty, completeness is not the point — and leave out any you would be "
            "guessing at. A request that points at real songs should not come back with an empty list. "
            "Each entry is a title and an artist and nothing else: 'As It Was Harry Styles', never the "
            "name of the award or the album it came from."
        ),
    )
    exclude: list[Filter] = Field(
        default_factory=list, description="what the user asked to keep out: 'rock but no metal', 'except Tarkan'"
    )
    query: str | None = Field(default=None, description="for kind=play: '<song> <artist>' as the user said it")
    action: Literal["pause", "resume", "skip", "volume_up", "volume_down", "like", "dislike", "mute", "unmute"] | None = None
    reply: str = Field(default="", description="one short, friendly DJ sentence to show the user, in the user's language")
    limit: int = 8
    # filled in by the backend, never by the model: conditions it asked for that the catalog cannot
    # apply, so the answer can say so instead of quietly leaving them out
    unsupported: list[str] = Field(default_factory=list, exclude=True)
