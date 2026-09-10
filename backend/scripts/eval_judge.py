"""Do the songs that came back answer the request? A second opinion on the knowledge scenarios.

The ask suite checks the queue against a handful of songs named in advance, which is a floor worth
having and an unfair ceiling: there are hundreds of good answers to "songs about rain" and the list
holds five. This asks a model instead, and shows it only what a listener would see — the request,
and the titles and artists that came back. Never the cards, which is what retrieved them: a judge
reading those would only be agreeing with itself.

Reported as precision@5: of the first five songs in the queue, how many answer the request.

Usage: uv run --directory backend python scripts/eval_judge.py [--kinds theme,occasion,list]
"""

from __future__ import annotations

import argparse
import statistics
from collections import defaultdict
from pathlib import Path

import httpx
import yaml
from openai import OpenAI
from pydantic import BaseModel, Field

from caracal.config import get_settings

SUITE = Path(__file__).resolve().parents[1] / "evals" / "asks.yaml"

SYSTEM = """You are judging whether a music app answered a listener's request.

You are given the request, in the listener's own words, and the songs it played, by title and
artist. For each song say whether it genuinely answers the request — not whether it is a good song,
and not whether it is popular.

Be strict about what the request asked. A song is an answer to "songs about rain" only if it is
about rain; a merely melancholy song is not. A song answers "songs for a wedding" if people really
would play it at one. If you do not know the song, say unsure rather than guessing."""


class Verdict(BaseModel):
    title: str
    answers: bool = Field(description="does this song genuinely answer the request?")
    unsure: bool = False


class Verdicts(BaseModel):
    verdicts: list[Verdict]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8010")
    ap.add_argument("--kinds", default="theme,occasion,list")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--suite", type=Path, default=SUITE)
    args = ap.parse_args()

    scenarios = [s for s in yaml.safe_load(args.suite.read_text()) if s["kind"] in set(args.kinds.split(","))]
    client = httpx.Client(base_url=args.base, timeout=180.0)
    judge = OpenAI(api_key=get_settings().openai_api_key, timeout=120)
    settings = get_settings()

    scored: dict[str, list[float]] = defaultdict(list)
    print(f"{len(scenarios)} scenarios, judging the first {args.top} songs of each\n")
    for s in scenarios:
        pid = client.post("/profiles", json={"name": f"judge-{s['id']}"[:60]}).json()["id"]
        client.put(
            f"/profiles/{pid}/onboarding",
            json={"families": s.get("onboarding", ["pop", "rock"]), "decades": [], "moods": [], "seed_track_ids": []},
        )
        out = {}
        for turn in s["turns"]:
            out = client.post(f"/profiles/{pid}/command", json={"message": turn}).json()
        queue = out.get("queue") or client.post(f"/profiles/{pid}/queue", json={"size": 8, "exclude_ids": []}).json()
        songs = [(i["track"]["name"], i["track"]["primary_artist"]) for i in queue["items"][: args.top]]
        if not songs:
            print(f"  {s['id']:<12} no songs came back")
            scored[s["kind"]].append(0.0)
            continue
        listing = "\n".join(f"- {name} — {artist}" for name, artist in songs)
        answer = judge.responses.parse(
            model=settings.openai_model,
            instructions=SYSTEM,
            input=f"The listener asked: {s['turns'][-1]}\n\nThe app played:\n{listing}",
            text_format=Verdicts,
            temperature=0,
        ).output_parsed
        verdicts = answer.verdicts if answer else []
        good = sum(1 for v in verdicts if v.answers and not v.unsure)
        share = good / max(len(songs), 1)
        scored[s["kind"]].append(share)
        marks = "".join("+" if v.answers and not v.unsure else "?" if v.unsure else "." for v in verdicts)
        print(f"  {s['id']:<12} {share:>4.0%}  {marks:<6} {s['turns'][-1][:38]:<40} {songs[0][0][:22]} — {songs[0][1][:16]}")

    print(f"\n| kind | scenarios | precision@{args.top} |\n|---|---|---|")
    everything: list[float] = []
    for kind, shares in sorted(scored.items()):
        everything += shares
        print(f"| {kind} | {len(shares)} | {statistics.fmean(shares):.0%} |")
    print(f"| **all** | {len(everything)} | **{statistics.fmean(everything):.0%}** |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
