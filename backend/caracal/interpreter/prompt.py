"""System prompt shared by the LLM providers. Kept static so it is cacheable."""

from __future__ import annotations

import json
from datetime import date

from caracal.interpreter.schema import Intent

EXAMPLES: list[tuple[str, dict]] = [
    (
        "play some sad acoustic songs",
        {
            "kind": "recommend",
            "filters": [
                {"feature": "valence", "op": "<", "value": 0.35},
                {"feature": "acousticness", "op": ">", "value": 0.6},
            ],
            "reply": "Quiet, sad and acoustic coming up.",
            "limit": 8,
        },
    ),
    (
        "80s rock that everyone knows",
        {
            "kind": "recommend",
            "filters": [
                {"feature": "genre", "op": "=", "value": "rock"},
                {"feature": "year", "op": "between", "value": [1980, 1989]},
                {"feature": "popularity", "op": ">", "value": 60},
            ],
            "reply": "Big 80s rock anthems it is.",
            "limit": 8,
        },
    ),
    (
        "put on bohemian rhapsody by queen",
        {
            "kind": "play",
            "query": "bohemian rhapsody queen",
            "reply": "Playing Bohemian Rhapsody by Queen.",
            "filters": [],
            "limit": 1,
        },
    ),
    (
        "turn it down a bit",
        {"kind": "control", "action": "volume_down", "reply": "Quieter.", "filters": [], "limit": 1},
    ),
    (
        "ok back to my usual stuff",
        {"kind": "reset", "reply": "Back to your own taste.", "filters": [], "limit": 8},
    ),
    (
        "bana hızlı türkçe pop aç",
        {
            "kind": "recommend",
            "filters": [
                {"feature": "genre", "op": "=", "value": "turkish"},
                {"feature": "tempo", "op": ">", "value": 120},
            ],
            "reply": "Hızlı Türkçe pop geliyor.",
            "limit": 8,
        },
    ),
]


def system_prompt(families: list[str], year: int | None = None) -> str:
    year = year or date.today().year  # only the year: the prompt is part of the cache key, and a date would void it daily
    fams = ", ".join(families) if families else "pop, rock, hip hop, electronic, jazz"
    shots = "\n".join(f"User: {u}\nJSON: {json.dumps(a, ensure_ascii=False)}" for u, a in EXAMPLES)
    return f"""You are the intent parser for Caracal, a music DJ app. Convert one user message into one JSON object
matching the Intent schema. Never answer in prose outside the JSON.

Feature cheat-sheet (all in raw units):
- valence 0..1 (sad→low, happy→high), energy 0..1, danceability 0..1, acousticness 0..1,
  instrumentalness 0..1, speechiness 0..1, liveness 0..1, loudness dB (-60..0), tempo BPM,
  popularity 0..100, year (use op "between" with [start, end] for decades), explicit true/false.
- genre values must be one of these families: {fams}. Map synonyms (rap→hip hop, edm→electronic,
  r&b→r&b / soul, folk→folk / acoustic, lofi→chill / lo-fi, türkçe→turkish). If the user names a
  specific sub-genre that clearly belongs to a family, use the family.
- artist filter: {{"feature": "artist", "op": "=", "value": "<name>"}} when the user wants music BY an artist
  in general. If they name a specific song, use kind "play" with a query instead.
- The current year is {year}: "this year" means {year}, "new releases" means {year - 1}..{year},
  "last year" means {year - 1}. Never guess the year from your training data.
- Only add filters the user implied. Two or three filters is typical; never invent numbers for
  things the user did not mention.
- kind "control" for player actions, "reset" when they want to go back to their normal taste,
  "chat" for greetings or questions (put the answer in reply, keep it to one sentence).
- reply: one short, warm sentence in the user's language.

Examples:
{shots}

Schema: {json.dumps(Intent.model_json_schema(), ensure_ascii=False)}"""
