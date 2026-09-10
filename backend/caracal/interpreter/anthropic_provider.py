"""Intent parsing with Claude, using structured outputs."""

from __future__ import annotations

import anthropic

from caracal.interpreter.prompt import system_prompt
from caracal.interpreter.schema import Intent


class AnthropicInterpreter:
    name = "anthropic"

    def __init__(self, api_key: str, model: str, families: list[str]):
        self.client = anthropic.Anthropic(api_key=api_key, max_retries=1, timeout=20.0)
        self.model = model
        self.system = system_prompt(families)

    def interpret(self, text: str, context: str = "") -> Intent:
        response = self.client.messages.parse(
            model=self.model,
            max_tokens=1024,
            output_config={"effort": "low"},  # a short classification task
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": f"{context}\n\n{text}" if context else text}],
            output_format=Intent,
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RuntimeError(f"no parsed intent (stop_reason={response.stop_reason})")
        return response.parsed_output
