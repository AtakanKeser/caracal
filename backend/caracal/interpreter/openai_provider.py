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

    def interpret(self, text: str) -> Intent:
        response = self.client.responses.parse(
            model=self.model,
            instructions=self.system,
            input=text,
            text_format=Intent,
        )
        parsed = response.output_parsed
        if parsed is None:
            raise RuntimeError("no parsed intent from OpenAI")
        return parsed
