"""Phrasebook access for the offline engine (seven languages, identical key sets)."""
from __future__ import annotations

import re

from app.ai.i18n.phrases_a import EN, ES, HI, MR
from app.ai.i18n.phrases_b import BN, TA, TE
from app.contracts import LANGUAGES

PHRASES: dict[str, dict[str, str]] = {"en": EN, "hi": HI, "mr": MR, "ta": TA, "te": TE, "bn": BN, "es": ES}

#: Unicode block of each non-Latin target script (used to verify output language).
SCRIPT_RANGES: dict[str, tuple[int, int]] = {
    "hi": (0x0900, 0x097F), "mr": (0x0900, 0x097F), "bn": (0x0980, 0x09FF),
    "ta": (0x0B80, 0x0BFF), "te": (0x0C00, 0x0C7F),
}
_SPANISH_MARKERS = re.compile(r"\b(?:el|la|los|las|de|su|sus|que|si|en|como|llame|usted|tome|cada|para)\b", re.IGNORECASE)
_ENGLISH_MARKERS = re.compile(r"\b(?:the|your|you|and|with|call|take|every|have|will)\b", re.IGNORECASE)


def normalize_language(language: str | None) -> str:
    code = (language or "en").lower()
    return code if code in PHRASES else "en"


def language_name(language: str) -> str:
    return LANGUAGES.get(normalize_language(language), "English")


def t(language: str, key: str, **values: object) -> str:
    """Translate ``key`` into ``language`` and fill the placeholders."""
    table = PHRASES[normalize_language(language)]
    template = table.get(key)
    if template is None:                      # cannot happen while the key sets are identical
        template = EN[key]
    return template.format(**values) if values else template


def join_and(language: str, items: list[str]) -> str:
    items = [item for item in items if item]
    if len(items) <= 1:
        return "".join(items)
    conjunction = t(language, "and")
    return ", ".join(items[:-1]) + f" {conjunction} " + items[-1]


def days_text(language: str, days: int) -> str:
    return t(language, "day_one") if int(days) == 1 else t(language, "day_many", n=int(days))


def script_share(text: str, language: str) -> float:
    """Share of letters in ``text`` that belong to the target script (1.0 for Latin targets)."""
    language = normalize_language(language)
    if language not in SCRIPT_RANGES:
        return 1.0
    low, high = SCRIPT_RANGES[language]
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for ch in letters if low <= ord(ch) <= high) / len(letters)


def looks_like_language(text: str, language: str) -> bool:
    """Cheap language check used by the safety critic."""
    language = normalize_language(language)
    if language in SCRIPT_RANGES:
        # Drug names, phone numbers, the hospital name and "kg" stay in Latin script.
        return script_share(text, language) >= 0.5
    spanish = len(_SPANISH_MARKERS.findall(text))
    english = len(_ENGLISH_MARKERS.findall(text))
    if language == "es":
        return spanish > english
    return english >= spanish
