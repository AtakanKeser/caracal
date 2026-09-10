"""Natural-language DJ commands -> structured intents.

Provider order: rule fast-path for player controls, then Anthropic or OpenAI (whichever is
configured), then the rule-based fallback so the app keeps working without any API key.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time

from caracal.catalog import FAMILY_ALIASES, NUMERIC_FEATURES, fold
from caracal.config import Settings, get_settings
from caracal.interpreter.rules import RulesInterpreter
from caracal.interpreter.schema import Filter, Intent
from caracal.recommender import describe_filters

log = logging.getLogger("caracal.interpreter")

# after a failure the LLM is skipped for a while so every chat message does not wait on a dead API
QUOTA_BACKOFF_S = 600.0  # auth / billing problems will not fix themselves quickly
ERROR_BACKOFF_S = 60.0  # transient network / rate-limit errors

# the rule parser has no notion of negation and drops nuance, so it may only answer on its own for
# short sentences that mean exactly what they say
MAX_RULE_WORDS = 6
NEGATIONS = re.compile(
    r"\b(not|no|without|except|isn'?t|ain'?t|don'?t|dont|never|less|instead|"
    r"hari[cç]|d[iı][sş][iı]nda|olmasin|olmasın|istemiyorum|sevmiyorum|de[gğ]il|yok)\b"
)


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

    def interpret(self, text: str, allow_llm: bool = True, context: str = "") -> Intent:
        return self.interpret_with_source(text, allow_llm, context)[0]

    def interpret_with_source(self, text: str, allow_llm: bool = True, context: str = "") -> tuple[Intent, str]:
        """Returns (intent, source) where source is "llm", "rules-fast" (the rule parser was sure
        enough to answer on its own) or "rules" (fallback). Only "llm" costs money.

        `context` is what the listener is in the middle of — the request steering the queue and what
        it is playing — so that "aynısı ama daha hareketli" has something to be the same as. The
        rules never see it: a message that leans on what came before is not one they can read.
        """
        text = text.strip()
        if not text:
            return Intent(kind="chat", reply="Say something like “play some 80s rock” or “skip”."), "rules"
        free = self.interpret_free(text)
        if free is not None:
            return free
        if allow_llm and self.llm is not None and time.monotonic() >= self._llm_paused_until:
            try:
                intent = self.llm.interpret(text, context)
                return _sanitise(intent), "llm"
            except Exception as exc:  # network, auth, schema … fall back, never break playback
                self._pause_llm(exc)
        return _sanitise(self.rules.interpret(text)), "rules"

    def interpret_free(self, text: str) -> tuple[Intent, str] | None:
        """The answers that cost nothing and need no memory: player controls, and requests the rules
        read completely. Callers ask this before any cache, so a stale model answer for "sustur" can
        never outrank the control it plainly is."""
        text = text.strip()
        quick = self.rules.quick_control(text)
        if quick:
            return quick, "rules"
        if self.settings.rules_fast_path:
            confident = self._confident_rules(text)
            if confident is not None:
                return _sanitise(confident), "rules-fast"
        return None

    def _confident_rules(self, text: str) -> Intent | None:
        """A rule parse trustworthy enough to skip the model: a short sentence, no negation, and
        the parser actually recognised something (a genre, an era, a mood or a named song).

        The reply is built from the filters instead of the model's sentence, so it stays honest
        about what was understood; it is plainer, and in English whatever the user wrote.
        """
        low = text.lower()
        if len(low.split()) > MAX_RULE_WORDS or NEGATIONS.search(low):
            return None
        intent = self.rules.interpret(text)
        if intent.kind == "play" and intent.query:
            return intent
        if len(self.rules._find_genres(self.rules.normalise(text))) > 1:
            return None  # "turkish jazz": one genre, both, or a style? the model decides, not a first match
        if self.rules.unexplained(text):
            return None  # a name, "before 1980", "calmer": meaning the rules cannot see
        if intent.kind != "recommend" or not intent.filters:
            return None  # "chat" means the parser gave up; controls already went through quick_control
        label = describe_filters([f.model_dump() for f in intent.filters]).replace(" · ", ", ")
        intent.reply = f"{label.capitalize()} coming up."
        return intent

    @property
    def cache_version(self) -> str:
        """Identifies the model and prompt behind a cached intent. Change either and the old
        entries simply stop matching, so there is nothing to migrate or purge."""
        if self.llm is None:
            return ""
        raw = f"{self.llm.name}:{getattr(self.llm, 'model', '')}:{getattr(self.llm, 'system', '')}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    @property
    def llm_available(self) -> bool:
        return self.llm is not None and time.monotonic() >= self._llm_paused_until


# names a model reaches for that the catalog calls something else, and the unit it means them in
ALIASES = {"duration": ("duration_ms", 1000.0), "length": ("duration_ms", 1000.0), "bpm": ("tempo", 1.0)}
KNOWN_FEATURES = set(NUMERIC_FEATURES) | {"genre", "family", "artist", "explicit", "language"}


def _families() -> set[str]:
    from caracal.catalog import get_catalog

    try:
        return set(get_catalog().families)
    except Exception:  # no catalog loaded (a unit test, a script): the repair simply does not apply
        return set()


def _sanitise(intent: Intent) -> Intent:
    """Clamp values the model may have got slightly wrong, and set aside what cannot be applied.

    A filter over a feature the catalog does not have used to be dropped without a word, so
    "4 dakikadan uzun olmasın" came back as `duration <= 240` and simply did not happen. Names the
    catalog knows under another name are translated; anything left is recorded so the answer can
    admit it rather than pretend. Exclusions go through the same check: left unchecked, "no sad
    ones" over a feature we do not have negated a rule that matched everything and emptied the
    catalog.
    """
    intent.filters = _apply_to(intent.filters, intent)
    intent.exclude = _apply_to(intent.exclude, intent)
    intent.limit = max(1, min(int(intent.limit or 8), 20))
    return intent


def _apply_to(filters: list[Filter], intent: Intent) -> list[Filter]:
    cleaned: list[Filter] = []
    for f in filters:
        feat = f.feature.lower().strip()
        if feat in ALIASES:
            feat, scale = ALIASES[feat]
            if isinstance(f.value, (int, float)):
                f.value = float(f.value) * scale
            elif isinstance(f.value, list):
                f.value = [float(v) * scale for v in f.value]
        if feat == "artist" and isinstance(f.value, str):
            # "türkçe rap" keeps coming back as artist = turkish. A language or a place is not a
            # performer, and when the catalog has a family by that name that is plainly what was meant.
            family = FAMILY_ALIASES.get(fold(f.value), fold(f.value))
            if family in _families():
                feat, f.value = "genre", family
        if feat not in KNOWN_FEATURES:
            intent.unsupported.append(f.feature)
            continue
        if feat in {"danceability", "energy", "valence", "acousticness", "instrumentalness", "speechiness", "liveness"}:
            if isinstance(f.value, (int, float)) and f.value > 1.0:
                f.value = float(f.value) / 100.0 if f.value <= 100 else 1.0
        if feat == "year" and f.op == "between" and isinstance(f.value, list) and len(f.value) == 2:
            lo, hi = sorted(float(x) for x in f.value)
            f.value = [lo, hi]
        f.feature = feat
        cleaned.append(f)
    return cleaned


__all__ = ["Interpreter", "Intent", "Filter", "RulesInterpreter"]
