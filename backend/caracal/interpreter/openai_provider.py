"""Intent parsing with an OpenAI model, using structured outputs (Responses API)."""

from __future__ import annotations

from openai import OpenAI

from caracal.interpreter.prompt import system_prompt
from caracal.interpreter.schema import Intent


class OpenAIInterpreter:
    name = "openai"

    def __init__(self, api_key: str, model: str, families: list[str]):
        self.client = OpenAI(api_key=api_key, max_retries=1, timeout=20.0)
        self.model = model
        self.system = system_prompt(families)

    def interpret(self, text: str, context: str = "") -> Intent:
        # temperature 0: this is a parser, and the same sentence should become the same plan every
        # time. Left to the default, "ayrılık şarkıları" came back as a mood filter in one run and
        # a description in the next, which makes both the cache and any measurement meaningless.
        response = self.client.responses.parse(
            model=self.model,
            instructions=self.system,
            input=f"{context}\n\n{text}" if context else text,
            text_format=Intent,
            temperature=0,
        )
        parsed = response.output_parsed
        if parsed is None:
            raise RuntimeError("no parsed intent from OpenAI")
        return parsed
