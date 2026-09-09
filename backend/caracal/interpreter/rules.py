"""Deterministic interpreter. Used for instant player controls, as the offline fallback,
and in tests. English and a little Turkish."""

from __future__ import annotations

import re

from caracal.catalog import FAMILY_ALIASES
from caracal.interpreter.schema import Filter, Intent

CONTROL_PATTERNS: list[tuple[str, str]] = [
    (r"\b(skip|next|sonraki|geç|atla)\b", "skip"),
    (r"\b(pause|stop|hold on|dur|durdur)\b", "pause"),
    (r"\b(resume|continue|unpause|devam)\b", "resume"),
    (r"\b(louder|volume up|turn it up|sesi aç|sesi yükselt)\b", "volume_up"),
    (r"\b(quieter|volume down|turn it down|sesi kıs|sesi azalt)\b", "volume_down"),
    (r"\b(mute|sessiz)\b", "mute"),
    (r"\b(unmute)\b", "unmute"),
    (r"^(like|love (this|it)|beğendim|süper)\b", "like"),
    (r"^(dislike|hate (this|it)|beğenmedim)\b", "dislike"),
]

RESET_PATTERNS = r"\b(reset|surprise me|anything|whatever|back to normal|normal mode|my taste|şaşırt|karışık|normal)\b"

MOODS: dict[str, list[Filter]] = {
    "sad": [Filter(feature="valence", op="<", value=0.35)],
    "melancholic": [Filter(feature="valence", op="<", value=0.35), Filter(feature="energy", op="<", value=0.5)],
    "hüzünlü": [Filter(feature="valence", op="<", value=0.35)],
    "happy": [Filter(feature="valence", op=">", value=0.65)],
    "upbeat": [Filter(feature="valence", op=">", value=0.6), Filter(feature="energy", op=">", value=0.6)],
    "mutlu": [Filter(feature="valence", op=">", value=0.65)],
    "neşeli": [Filter(feature="valence", op=">", value=0.65)],
    "dark": [Filter(feature="valence", op="<", value=0.3), Filter(feature="energy", op=">", value=0.5)],
    "karanlık": [Filter(feature="valence", op="<", value=0.3), Filter(feature="energy", op=">", value=0.5)],
    "chill": [Filter(feature="energy", op="<", value=0.45)],
    "calm": [Filter(feature="energy", op="<", value=0.4)],
    "relax": [Filter(feature="energy", op="<", value=0.4)],
    "sakin": [Filter(feature="energy", op="<", value=0.4)],
    "energetic": [Filter(feature="energy", op=">", value=0.75)],
    "hype": [Filter(feature="energy", op=">", value=0.8), Filter(feature="danceability", op=">", value=0.6)],
    "enerjik": [Filter(feature="energy", op=">", value=0.75)],
    "workout": [Filter(feature="energy", op=">", value=0.75), Filter(feature="tempo", op=">", value=115)],
    "gym": [Filter(feature="energy", op=">", value=0.75), Filter(feature="tempo", op=">", value=115)],
    "party": [Filter(feature="danceability", op=">", value=0.7), Filter(feature="energy", op=">", value=0.65)],
    "dance": [Filter(feature="danceability", op=">", value=0.7)],
    "danceable": [Filter(feature="danceability", op=">", value=0.7)],
    "focus": [Filter(feature="instrumentalness", op=">", value=0.5), Filter(feature="energy", op="<", value=0.6)],
    "study": [Filter(feature="instrumentalness", op=">", value=0.5), Filter(feature="energy", op="<", value=0.6)],
    "sleep": [Filter(feature="energy", op="<", value=0.3), Filter(feature="acousticness", op=">", value=0.5)],
    "acoustic": [Filter(feature="acousticness", op=">", value=0.6)],
    "akustik": [Filter(feature="acousticness", op=">", value=0.6)],
    "instrumental": [Filter(feature="instrumentalness", op=">", value=0.6)],
    "enstrümantal": [Filter(feature="instrumentalness", op=">", value=0.6)],
    "slow": [Filter(feature="tempo", op="<", value=95)],
    "yavaş": [Filter(feature="tempo", op="<", value=95)],
    "fast": [Filter(feature="tempo", op=">", value=130)],
    "hızlı": [Filter(feature="tempo", op=">", value=130)],
    "loud": [Filter(feature="loudness", op=">", value=-6)],
    "quiet": [Filter(feature="loudness", op="<", value=-12)],
    "popular": [Filter(feature="popularity", op=">", value=65)],
    "hits": [Filter(feature="popularity", op=">", value=65)],
    "popüler": [Filter(feature="popularity", op=">", value=65)],
    "underground": [Filter(feature="popularity", op="<", value=35)],
    "obscure": [Filter(feature="popularity", op="<", value=35)],
    "deep cuts": [Filter(feature="popularity", op="<", value=40)],
    "clean": [Filter(feature="explicit", op="=", value=False)],
    "nothing explicit": [Filter(feature="explicit", op="=", value=False)],
    "no explicit": [Filter(feature="explicit", op="=", value=False)],
    "not explicit": [Filter(feature="explicit", op="=", value=False)],
    "non-explicit": [Filter(feature="explicit", op="=", value=False)],
    "family friendly": [Filter(feature="explicit", op="=", value=False)],
    "küfürsüz": [Filter(feature="explicit", op="=", value=False)],
    "motivat": [Filter(feature="energy", op=">", value=0.7), Filter(feature="valence", op=">", value=0.55)],
    "romantic": [Filter(feature="valence", op="between", value=[0.35, 0.7]), Filter(feature="energy", op="<", value=0.55)],
    "romantik": [Filter(feature="valence", op="between", value=[0.35, 0.7]), Filter(feature="energy", op="<", value=0.55)],
}

ERA_RE = re.compile(r"\b(?:(19|20)(\d)0s|(\d)0s|(?:19|20)\d\d)\b")
ERA_WORDS = {"sixties": 1960, "seventies": 1970, "eighties": 1980, "nineties": 1990, "oldies": 1960, "retro": 1980}
PLAY_RE = re.compile(r"^(?:play|put on|çal|aç)\s+(?:me\s+)?(?:some\s+|a\s+|the\s+)?(.+?)$", re.IGNORECASE)
BY_RE = re.compile(r"^(.+?)\s+(?:by|from|-)\s+(.+)$", re.IGNORECASE)


class RulesInterpreter:
    def __init__(self, families: list[str] | None = None):
        self.families = families or []
        words = set(self.families) | set(FAMILY_ALIASES)
        for fam in self.families:
            words.add(fam.split(" / ")[0])
            for piece in fam.split(" / "):
                words.add(piece.strip())
        # longest first so "hip hop" beats "pop"
        self.genre_words = sorted(words, key=len, reverse=True)

    # ------------------------------------------------------------ fast path
    def quick_control(self, text: str) -> Intent | None:
        low = self.normalise(text)
        if len(low.split()) > 4:
            return None  # long sentences go to the LLM
        for pat, action in CONTROL_PATTERNS:
            if re.search(pat, low):
                return Intent(kind="control", action=action, reply=_control_reply(action))
        if re.search(RESET_PATTERNS, low):
            return Intent(kind="reset", reply="Back to your own taste. I'll pick freely.")
        return None

    # ------------------------------------------------------------ full parse
    @staticmethod
    def normalise(text: str) -> str:
        return text.lower().strip()

    def interpret(self, text: str) -> Intent:
        low = self.normalise(text)
        ctrl = self.quick_control(low)
        if ctrl:
            return ctrl
        # longer sentences: a control word only counts when it leads the sentence
        # ("skip this one please" yes, "put on the next episode by dr dre" no)
        for pat, action in CONTROL_PATTERNS:
            if re.match(rf"^(?:please |can you |could you |lütfen )?(?:{pat})", low):
                return Intent(kind="control", action=action, reply=_control_reply(action))
        if re.search(RESET_PATTERNS, low) and len(low.split()) <= 6:
            return Intent(kind="reset", reply="Back to your own taste.")

        filters: list[Filter] = []
        seen: set[str] = set()

        for word, fs in MOODS.items():
            if _has_word(word, low):  # "sad" must not fire inside "sadece"
                for f in fs:
                    if f.feature not in seen:
                        filters.append(f.model_copy())
                        seen.add(f.feature)

        genre = self._find_genre(low)
        if genre:
            filters.append(Filter(feature="genre", op="=", value=genre))

        era = self._find_era(low)
        if era:
            filters.append(Filter(feature="year", op="between", value=[float(era[0]), float(era[1])]))

        # "play X by Y" with no recognised descriptors -> a specific request
        m = PLAY_RE.match(text.strip())
        if m and not filters:
            q = m.group(1).strip(" .!?")
            if len(q) > 1 and not any(w in q.lower() for w in ("song", "music", "something", "şarkı", "müzik")):
                q = BY_RE.sub(r"\1 \2", q)  # "bohemian rhapsody by queen" -> "bohemian rhapsody queen"
                return Intent(kind="play", query=q, reply=f"Looking for “{q}”…")

        if not filters:
            return Intent(
                kind="chat", reply="Tell me a mood, a genre, a decade, or a song. For example “play chill 90s hip hop”."
            )
        return Intent(kind="recommend", filters=filters, reply="On it.")

    def _find_genre(self, low: str) -> str | None:
        return (self._find_genres(low) or [None])[0]

    def _find_genres(self, low: str) -> list[str]:
        """Every genre word in the sentence, canonical, in order of appearance."""
        found: list[str] = []
        for w in self.genre_words:
            if re.search(rf"(?<![\w&]){re.escape(w)}(?![\w&])", low):
                canon = FAMILY_ALIASES.get(w, w)  # canonical family name when we know it
                if canon not in found:
                    found.append(canon)
        return found

    @staticmethod
    def _find_era(low: str) -> tuple[int, int] | None:
        """A decade word or token -> its ten years; a bare year -> that year alone, because someone
        asking for 2026 wants what came out this year, not the whole decade."""
        for word, decade in ERA_WORDS.items():
            if _has_word(word, low):
                return decade, decade + 9
        m = ERA_RE.search(low)
        if not m:
            return None
        token = m.group(0)
        if token.endswith("s"):
            digits = token[:-1]
            if len(digits) == 2:  # 80s
                d = int(digits[0])
                decade = 1900 + d * 10 if d >= 3 else 2000 + d * 10
            else:
                decade = int(digits)  # 1980s
            return decade, decade + 9
        year = int(token)
        return year, year


def _has_word(word: str, low: str) -> bool:
    """Whole-word match: a keyword must not fire inside another word ("sad" in "sadece")."""
    return re.search(rf"(?<![\w&]){re.escape(word)}(?![\w&])", low) is not None


def _control_reply(action: str) -> str:
    return {
        "skip": "Skipping.",
        "pause": "Paused.",
        "resume": "Playing.",
        "volume_up": "Louder.",
        "volume_down": "Quieter.",
        "mute": "Muted.",
        "unmute": "Sound is back.",
        "like": "Noted, more like this.",
        "dislike": "Got it, less of that.",
    }.get(action, "Done.")
