"""Natural-language DJ commands -> structured intents.

Provider order: rule fast-path for player controls, then Anthropic or OpenAI (whichever is
configured), then the rule-based fallback so the app keeps working without any API key.
"""

from __future__ import annotations

import logging
import time

from caracal.config import Settings, get_settings
from caracal.interpreter.rules import RulesInterpreter
from caracal.interpreter.schema import Filter, Intent

log = logging.getLogger("caracal.interpreter")

# after a failure the LLM is skipped for a while so every chat message does not wait on a dead API
QUOTA_BACKOFF_S = 600.0  # auth / billing problems will not fix themselves quickly
ERROR_BACKOFF_S = 60.0  # transient network / rate-limit errors


class Interpreter:
    def __init__(self, settings: Settings | None = None, families: list[str] | None = None):
        self.settings = settings or get_settings()
        self.families = families or []
        self.rules = RulesInterpreter(self.families)
        self.llm = self._make_llm()
        self._llm_paused_until = 0.0
        self._llm_pause_reason = ""

    @property
    def provider(self) -> str:
        if self.llm is None:
            return "rules"
        if time.monotonic() < self._llm_paused_until:
            return f"rules ({self.llm.name} paused: {self._llm_pause_reason})"
        return self.llm.name

    def _pause_llm(self, exc: Exception) -> None:
        msg = str(exc).lower()
        status = getattr(exc, "status_code", None)
        if status in (401, 403) or any(w in msg for w in ("quota", "credit", "insufficient", "api key", "authentication")):
            secs, reason = QUOTA_BACKOFF_S, "quota or auth"
        else:
            secs, reason = ERROR_BACKOFF_S, "error"
        self._llm_paused_until = time.monotonic() + secs
        self._llm_pause_reason = reason
        log.warning("LLM interpreter %s failed (%s); using rules for the next %.0fs", self.llm.name, str(exc)[:200], secs)

    def _make_llm(self):
        s = self.settings
        choice = s.interpreter
        if choice in ("auto", "anthropic") and s.anthropic_api_key:
            from caracal.interpreter.anthropic_provider import AnthropicInterpreter

            return AnthropicInterpreter(s.anthropic_api_key, s.anthropic_model, self.families)
        if choice in ("auto", "openai") and s.openai_api_key:
            from caracal.interpreter.openai_provider import OpenAIInterpreter

            return OpenAIInterpreter(s.openai_api_key, s.openai_model, self.families)
        return None

    def interpret(self, text: str, allow_llm: bool = True) -> Intent:
        return self.interpret_with_source(text, allow_llm)[0]

    def interpret_with_source(self, text: str, allow_llm: bool = True) -> tuple[Intent, str]:
        """Returns (intent, "llm" | "rules"); the caller can meter LLM use per plan."""
        text = text.strip()
        if not text:
            return Intent(kind="chat", reply="Say something like “play some 80s rock” or “skip”."), "rules"
        quick = self.rules.quick_control(text)
        if quick:
            return quick, "rules"
        if allow_llm and self.llm is not None and time.monotonic() >= self._llm_paused_until:
            try:
                intent = self.llm.interpret(text)
                return _sanitise(intent), "llm"
            except Exception as exc:  # network, auth, schema … fall back, never break playback
                self._pause_llm(exc)
        return _sanitise(self.rules.interpret(text)), "rules"

    @property
    def llm_available(self) -> bool:
        return self.llm is not None and time.monotonic() >= self._llm_paused_until


def _sanitise(intent: Intent) -> Intent:
    """Clamp values the model may have got slightly wrong."""
    cleaned: list[Filter] = []
    for f in intent.filters:
        feat = f.feature.lower().strip()
        if feat in {"danceability", "energy", "valence", "acousticness", "instrumentalness", "speechiness", "liveness"}:
            if isinstance(f.value, (int, float)) and f.value > 1.0:
                f.value = float(f.value) / 100.0 if f.value <= 100 else 1.0
        if feat == "year" and f.op == "between" and isinstance(f.value, list) and len(f.value) == 2:
            lo, hi = sorted(float(x) for x in f.value)
            f.value = [lo, hi]
        f.feature = feat
        cleaned.append(f)
    intent.filters = cleaned
    intent.limit = max(1, min(int(intent.limit or 8), 20))
    return intent


__all__ = ["Interpreter", "Intent", "Filter", "RulesInterpreter"]
