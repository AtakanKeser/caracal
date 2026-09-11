"""What the enrichment scripts share about reading a model's answers: pairing them with what was asked,
reading a finished batch line, and what the tokens cost.

Kept free of anything but the standard library, so a script that imports it runs without the dev group.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# $ per million tokens, from the provider's pricing page on 2026-09-09; used only to report a cost
PRICES = {"gpt-5.4-nano": (0.20, 1.25), "gpt-5.4-mini": (0.75, 4.50), "gpt-5-nano": (0.05, 0.40), "gpt-4.1-nano": (0.10, 0.40)}


@dataclass
class MatchCounts:
    by_id: int = 0
    by_position: int = 0
    unanswered: int = 0  # asked, no usable answer: left for a later run
    dropped: int = 0  # answers for ids never asked, or a second answer for the same id

    def __add__(self, other: MatchCounts) -> MatchCounts:
        return MatchCounts(
            self.by_id + other.by_id,
            self.by_position + other.by_position,
            self.unanswered + other.unanswered,
            self.dropped + other.dropped,
        )


def match_answers[T](asked: list[str], answers: list[T], id_of: Callable[[T], str]) -> tuple[list[tuple[str, T]], MatchCounts]:
    """Pair every song asked about with its answer: by id, and by position when the model miscopied the id.

    A model copying 22-character ids back gets one wrong now and then (gpt-5.4-mini: 4 of 484 in the genre
    evaluation, 5 of 820 in its check), and matching by id alone threw those answers away. Position is
    trusted only as the evaluation trusted it, and a little less: the answer list is as long as the
    request, every answer that did match by id sits at its own position, and the answer in the slot
    carries an id that was never asked. An id that comes back twice proves one copy was miscopied, so it
    is kept only from its own slot, and only when the list is as long as the request. Anything else is
    dropped rather than guessed at."""
    wanted = set(asked)
    own: dict[str, int] = {}
    for p, tid in enumerate(asked):
        own.setdefault(tid, p)
    same_length = len(answers) == len(asked)
    slots: dict[str, list[int]] = {}
    for k, answer in enumerate(answers):
        tid = id_of(answer)
        if tid in wanted:
            slots.setdefault(tid, []).append(k)
    found: dict[str, int] = {}
    for tid, ks in slots.items():
        if len(ks) == 1:
            found[tid] = ks[0]
        elif same_length and own[tid] in ks:
            found[tid] = own[tid]
    in_order = same_length and all(k == own[t] for t, k in found.items())
    pairs: list[tuple[str, T]] = []
    counts = MatchCounts()
    for p, tid in enumerate(asked):
        if tid in found:
            pairs.append((tid, answers[found[tid]]))
            counts.by_id += 1
        elif in_order and id_of(answers[p]) not in wanted:
            pairs.append((tid, answers[p]))
            counts.by_position += 1
        else:
            counts.unanswered += 1
    counts.dropped = len(answers) - len(pairs)
    return pairs, counts


@dataclass
class Usage:
    input: int = 0
    output: int = 0
    cached: int = 0
    reasoning: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input + other.input, self.output + other.output, self.cached + other.cached, self.reasoning + other.reasoning
        )

    @classmethod
    def read(cls, usage: Any) -> Usage:
        """Token counts from a response's usage block, whether the SDK's object or a batch body's dict."""
        if not usage:
            return cls()

        def get(obj: Any, name: str) -> Any:
            return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)

        return cls(
            int(get(usage, "input_tokens") or 0),
            int(get(usage, "output_tokens") or 0),
            int(get(get(usage, "input_tokens_details") or {}, "cached_tokens") or 0),
            int(get(get(usage, "output_tokens_details") or {}, "reasoning_tokens") or 0),
        )


@dataclass
class BatchOutput:
    text: str
    usage: Usage
    effort: str | None  # the reasoning effort the response reports it ran with
    temperature: float | None


def read_batch_line(line: dict) -> BatchOutput:
    """The output text, usage and request shape of one line of a finished batch, or empty text, zero usage
    and no shape when that request failed."""
    if line.get("error") or (line.get("response") or {}).get("status_code") != 200:
        return BatchOutput("", Usage(), None, None)
    body = line["response"].get("body") or {}
    text = "".join(
        part.get("text", "")
        for item in body.get("output") or []
        for part in item.get("content") or []
        if part.get("type") == "output_text"
    )
    reasoning = body.get("reasoning")
    effort = reasoning.get("effort") if isinstance(reasoning, dict) else None
    temperature = body.get("temperature")
    return BatchOutput(text, Usage.read(body.get("usage")), effort, None if temperature is None else float(temperature))


def cost(model: str, usage: Usage, batch: bool) -> float:
    """Dollars for these tokens at the listed price; batch work is charged at half."""
    p_in, p_out = PRICES.get(model, (0.0, 0.0))
    dollars = usage.input / 1e6 * p_in + usage.output / 1e6 * p_out
    return dollars / 2 if batch else dollars
