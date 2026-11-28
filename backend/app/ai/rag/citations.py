"""Citation bookkeeping.

Generators running on worker threads cannot hand out ``C1, C2...`` numbers themselves without
making the numbering depend on thread timing. Instead they embed a *marker* ``[[chunk_id]]`` in
their text (``CitationBook.marker``). The supervisor later calls ``resolve`` on the main thread,
which turns markers into ``[C#]`` in order of first appearance. Ids are therefore stable for a
given input and unique across everything resolved through the same book.
"""
from __future__ import annotations

import re
import threading
from typing import Any

from app.ai.rag.engine import Hit
from app.contracts import Citation

MARKER_RE = re.compile(r"\[\[([A-Za-z0-9_.-]+#\d+)\]\]")
CITE_RE = re.compile(r"\[C(\d+)\]")


class CitationBook:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, Hit] = {}
        self._ids: dict[str, str] = {}          # chunk_id -> "C3"
        self._order: list[str] = []             # chunk ids in id order

    # ---- collecting (any thread) ---------------------------------------------------------
    def note(self, hit: Hit) -> None:
        with self._lock:
            current = self._hits.get(hit.chunk_id)
            if current is None or hit.score > current.score:
                self._hits[hit.chunk_id] = hit

    def marker(self, hit: Hit) -> str:
        """Remember the hit and return its placeholder for use inside generated text."""
        self.note(hit)
        return f"[[{hit.chunk_id}]]"

    def markers(self, hits: list[Hit], limit: int = 2) -> str:
        return " ".join(self.marker(hit) for hit in hits[:limit])

    # ---- numbering (supervisor thread) ---------------------------------------------------
    def id_for(self, hit: Hit) -> str:
        """Assign (or look up) the citation id of a hit immediately."""
        self.note(hit)
        return self._assign(hit.chunk_id)

    def _assign(self, chunk_id: str) -> str:
        with self._lock:
            if chunk_id not in self._ids:
                self._order.append(chunk_id)
                self._ids[chunk_id] = f"C{len(self._order)}"
            return self._ids[chunk_id]

    def resolve(self, value: Any) -> Any:
        """Deep-copy ``value`` replacing every marker with its ``[C#]`` id. Markers whose hit is
        unknown are dropped."""
        if isinstance(value, str):
            def repl(match: re.Match[str]) -> str:
                chunk_id = match.group(1)
                if chunk_id not in self._hits:
                    return ""
                return f"[{self._assign(chunk_id)}]"
            text = MARKER_RE.sub(repl, value)
            text = re.sub(r"(\[C\d+\])(?:\s*\1)+", r"\1", text)      # collapse repeats
            text = re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", text)         # gap left by a dropped marker
            return re.sub(r"[ \t]+([.,;])", r"\1", text)
        if isinstance(value, dict):
            return {key: self.resolve(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.resolve(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.resolve(item) for item in value)
        return value

    # ---- reading -------------------------------------------------------------------------
    def citation(self, citation_id: str) -> Citation | None:
        with self._lock:
            try:
                chunk_id = self._order[int(citation_id.lstrip("C")) - 1]
            except (ValueError, IndexError):
                return None
            hit = self._hits[chunk_id]
        return {
            "id": citation_id, "doc_id": hit.doc_id, "doc_title": hit.doc_title,
            "section": hit.section, "chunk_id": hit.chunk_id, "snippet": hit.snippet,
            "score": hit.score,
        }

    def cited(self, *texts: Any) -> list[Citation]:
        """Citations referenced as ``[C#]`` anywhere in the given (already resolved) values,
        ordered by id."""
        numbers: set[int] = set()

        def walk(value: Any) -> None:
            if isinstance(value, str):
                numbers.update(int(num) for num in CITE_RE.findall(value))
            elif isinstance(value, dict):
                for item in value.values():
                    walk(item)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    walk(item)

        for text in texts:
            walk(text)
        out: list[Citation] = []
        for number in sorted(numbers):
            citation = self.citation(f"C{number}")
            if citation is not None:
                out.append(citation)
        return out

    def all(self) -> list[Citation]:
        with self._lock:
            count = len(self._order)
        return [c for c in (self.citation(f"C{i}") for i in range(1, count + 1)) if c is not None]

    def known_ids(self) -> set[str]:
        with self._lock:
            return set(self._ids.values())

    def numbered_hits(self) -> list[tuple[str, Hit]]:
        """(id, hit) pairs that already have an id, in id order (used to show passages to the LLM)."""
        with self._lock:
            return [(self._ids[chunk_id], self._hits[chunk_id]) for chunk_id in self._order]

    def strip_unknown(self, text: str) -> str:
        """Remove ``[C#]`` references that do not exist in this book (LLM hallucinated ids)."""
        known = self.known_ids()
        return CITE_RE.sub(lambda m: m.group(0) if f"C{m.group(1)}" in known else "", text or "")


def strip_markers(text: str) -> str:
    """Remove both unresolved markers and ``[C#]`` references (for patient-facing text)."""
    text = MARKER_RE.sub("", text or "")
    text = CITE_RE.sub("", text)
    return re.sub(r"[ \t]+([.,;])", r"\1", re.sub(r"[ \t]{2,}", " ", text)).strip()
