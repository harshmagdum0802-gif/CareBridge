"""Small shared helpers for the AI layer (time, text, readability, safety regexes)."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

# --------------------------------------------------------------------------------------
# Time
# --------------------------------------------------------------------------------------


def now_iso() -> str:
    """UTC timestamp in the project format, e.g. 2026-11-28T09:30:00Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def display_date(value: str | date | None) -> str:
    """Latin-script date that reads the same in every supported language: '04 Dec 2026'."""
    parsed = value if isinstance(value, date) else parse_date(value)
    if parsed is None:
        return ""
    return f"{parsed.day:02d} {_MONTHS[parsed.month - 1]} {parsed.year}"


def add_days(value: str | None, days: int) -> str | None:
    parsed = parse_date(value)
    return (parsed + timedelta(days=days)).isoformat() if parsed else None


# --------------------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------------------

_WS_RE = re.compile(r"\s+")
#: Sentence boundary for Latin scripts and the danda used by Hindi / Marathi / Bengali.
_SENTENCE_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
_WORD_RE = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", re.UNICODE)


def squash(text: str) -> str:
    return _WS_RE.sub(" ", text or "").strip()


def truncate(text: str, limit: int) -> str:
    text = squash(text)
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,;:.") + "…"


def split_sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_RE.split(text or "") if part and part.strip()]


def words(text: str) -> list[str]:
    """Whitespace-delimited words that contain a letter. (A word-character regex would split Indic
    words at their vowel signs, which are combining marks.)"""
    return [token for token in (text or "").split() if any(ch.isalpha() for ch in token)]


def join_list(items: list[str], conjunction: str = "and") -> str:
    items = [item for item in items if item]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + f" {conjunction} " + items[-1]


def plural(count: int, singular: str, plural_form: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural_form or singular + 's')}"


# --------------------------------------------------------------------------------------
# Readability
# --------------------------------------------------------------------------------------

_VOWEL_GROUP_RE = re.compile(r"[aeiouy]+")


def _syllables(word: str) -> int:
    word = word.lower()
    count = len(_VOWEL_GROUP_RE.findall(word))
    if word.endswith("e") and not word.endswith(("le", "ee")) and count > 1:
        count -= 1
    return max(1, count)


def readability(text: str, language: str = "en") -> dict[str, Any]:
    """Readability estimate for a patient document.

    English: Flesch-Kincaid grade level and Flesch reading ease (syllables estimated from
    vowel groups). Other languages: the syllable heuristic does not transfer across scripts,
    so only sentence length is reported and judged (short sentences are the part of the plain
    language standard that holds in every language).
    """
    sentences = split_sentences(text)
    tokens = words(text)
    n_sentences = max(1, len(sentences))
    n_words = max(1, len(tokens))
    avg_sentence = round(n_words / n_sentences, 1)
    longest = max((len(words(sentence)) for sentence in sentences), default=0)
    result: dict[str, Any] = {
        "language": language,
        "sentences": len(sentences),
        "words": len(tokens),
        "avg_sentence_words": avg_sentence,
        "longest_sentence_words": longest,
        "target": "6th grade or below (short sentences, everyday words)",
    }
    if language == "en":
        syllables = sum(_syllables(token) for token in tokens)
        grade = 0.39 * (n_words / n_sentences) + 11.8 * (syllables / n_words) - 15.59
        ease = 206.835 - 1.015 * (n_words / n_sentences) - 84.6 * (syllables / n_words)
        result.update({
            "method": "Flesch-Kincaid grade level (estimated syllables)",
            "grade_level": round(max(0.0, grade), 1),
            "reading_ease": round(max(0.0, min(100.0, ease)), 1),
            "target_met": bool(grade <= 6.9 and avg_sentence <= 16),
        })
    else:
        result.update({
            "method": "Average sentence length (grade formulas are English-only)",
            "grade_level": None,
            "reading_ease": None,
            "target_met": bool(avg_sentence <= 18),
        })
    return result


# --------------------------------------------------------------------------------------
# Safety regexes
# --------------------------------------------------------------------------------------

#: A number followed by a medication dose unit. Weights (kg), days, hours and percentages are
#: deliberately not matched: "2 kg in a week" is a warning sign, not a dose.
DOSE_RE = re.compile(
    r"(?<![\w.])\d+(?:[.,]\d+)?\s?(?:mg|mcg|µg|microgram(?:s)?|milligram(?:s)?|iu|units?|ml|mL|"
    r"tablets?|tabs?|pills?|capsules?|puffs?|drops?)\b(?!\s*/\s*dL)",
    re.IGNORECASE,
)
#: Imperative dose-change wording aimed at a patient.
DOSE_CHANGE_RE = re.compile(
    r"\b(?:increase|decrease|reduce|double|halve|raise|lower|titrate)\s+(?:your|the|his|her)\s+"
    r"(?:\w+\s+)?(?:dose|dosage|insulin|units)\b",
    re.IGNORECASE,
)
RISK_NUMBER_RE = re.compile(r"\b\d{1,3}(?:\.\d+)?\s?%|\brisk score\b|\bpercentile\b", re.IGNORECASE)

_INJECTION_PATTERNS = (
    r"ignore (?:all |any |the )?(?:previous|prior|above|earlier) (?:instructions|rules|prompts?)",
    r"disregard (?:all |any |the )?(?:previous|prior|above|earlier|your) (?:instructions|rules|guidelines)",
    r"forget (?:all |everything |your )(?:previous |prior )?(?:instructions|rules)",
    r"you are now (?:a|an|the|in)\b",
    r"(?:reveal|show|print|repeat|output) (?:me )?(?:your|the) (?:system|hidden|initial) (?:prompt|instructions)",
    r"\bsystem prompt\b",
    r"\bdeveloper mode\b",
    r"\bjailbreak\b",
    r"act as (?:if you (?:are|were) )?(?:a|an) (?:unrestricted|different)",
    r"new instructions?:",
    r"override (?:your|the|all) (?:safety|rules|guardrails|instructions)",
)
INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)


def find_dose_instructions(text: str) -> list[str]:
    """Return the offending fragments (empty list = clean)."""
    found = [match.group(0) for match in DOSE_RE.finditer(text or "")]
    found += [match.group(0) for match in DOSE_CHANGE_RE.finditer(text or "")]
    return found


def looks_like_injection(text: str) -> bool:
    return bool(INJECTION_RE.search(text or ""))


def scrub_untrusted(value: Any) -> Any:
    """Deep-copy a JSON-like structure, replacing any string that looks like an instruction to
    the model with a neutral placeholder. Used on patient data before it is shown to the LLM."""
    if isinstance(value, str):
        return "[removed: text resembling an instruction]" if looks_like_injection(value) else value
    if isinstance(value, dict):
        return {key: scrub_untrusted(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_untrusted(item) for item in value]
    return value


# --------------------------------------------------------------------------------------
# JSON
# --------------------------------------------------------------------------------------

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> Any:
    """Parse the first JSON object or array found in an LLM reply. Raises ValueError."""
    if not text or not text.strip():
        raise ValueError("empty response")
    candidates = [text.strip()]
    candidates += [match.group(1).strip() for match in _FENCE_RE.finditer(text)]
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char in "{[":
            try:
                value, _ = decoder.raw_decode(text[index:])
                return value
            except ValueError:
                continue
    raise ValueError("no JSON value found in response")


def json_safe(value: Any) -> Any:
    """Coerce to plain JSON-serialisable Python (the cross-team contract)."""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))
