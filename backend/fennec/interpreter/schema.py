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
    kind: Literal["recommend", "play", "control", "reset", "chat"] = Field(
        description=(
            "recommend: build a queue from filters; play: a specific song/artist the user named; "
            "control: player action; reset: clear filters and go back to the user's taste; "
            "chat: anything else (answer in reply)"
        )
    )
    filters: list[Filter] = Field(default_factory=list)
    query: str | None = Field(default=None, description="for kind=play: '<song> <artist>' as the user said it")
    action: Literal["pause", "resume", "skip", "volume_up", "volume_down", "like", "dislike", "mute", "unmute"] | None = None
    reply: str = Field(default="", description="one short, friendly DJ sentence to show the user")
    limit: int = 8
