"""AI service facade: the ONLY module the backend imports from ``app.ai``.

Signatures follow docs/INTERNAL_INTERFACES.md section 2. Everything is synchronous,
thread-safe after start-up and returns plain JSON-serialisable Python. Importing this module is
cheap: the knowledge-base index and the LLM client are built lazily (or by ``warm_up``).

Additions beyond the documented facade (optional for callers): ``chat_stream`` (token streaming
for the chat endpoint) and ``readability`` (reading-level estimate for edited summaries).
"""
from __future__ import annotations

import time
from typing import Any, Iterator

from app.ai import chat as chat_engine
from app.ai import discharge, reminders
from app.ai.agents.orchestrator import run_pipeline
from app.ai.agents.roster import roster
from app.ai.i18n import normalize_language
from app.ai.llm import get_llm
from app.ai.offline import rules
from app.ai.rag import METHOD, get_kb
from app.ai.util import json_safe
from app.ai.util import readability as _readability
from app.contracts import (AgentInfo, CarePipelineResult, ChatResult, ChatTurn, ContextTask, DischargeSummaryDraft,
                           KbDocument, KbDocumentDetail, KbSearchResponse, KbStats, Language, LlmStatus,
                           PatientContext, ReadingLevel, RecommendedIntervention, ReminderChannel, ReminderDraft,
                           ReminderPurpose, StepCallback)

__all__ = [
    "warm_up", "llm_status", "agent_roster", "kb_stats", "kb_documents", "kb_document", "kb_search",
    "recommend_interventions", "summarize_plan", "run_care_pipeline", "generate_discharge_summary",
    "rebuild_plain_text", "generate_reminder", "chat", "chat_suggestions", "chat_stream", "readability",
]


def warm_up() -> None:
    """Build the knowledge-base index and the LLM client. Optional: everything else is lazy."""
    get_kb().stats()
    get_llm().status()


# ---- status ----------------------------------------------------------------------------


def llm_status() -> LlmStatus:
    return get_llm().status()


def agent_roster() -> list[AgentInfo]:
    return roster()


# ---- knowledge base --------------------------------------------------------------------


def _document(doc: Any) -> KbDocument:
    return {"doc_id": doc.doc_id, "title": doc.title, "category": doc.category, "tags": list(doc.tags),
            "summary": doc.summary, "source": doc.source, "chunk_count": len(doc.chunks),
            "word_count": doc.word_count, "updated_at": doc.updated}


def kb_stats() -> KbStats:
    return get_kb().stats()  # type: ignore[return-value]


def kb_documents(category: str | None = None) -> list[KbDocument]:
    return [_document(doc) for doc in get_kb().documents(category)]


def kb_document(doc_id: str) -> KbDocumentDetail:
    """Raises KeyError(doc_id) if unknown."""
    doc = get_kb().document(doc_id)
    detail: KbDocumentDetail = {**_document(doc), "content": doc.body,  # type: ignore[typeddict-item]
                                "chunks": [{"chunk_id": chunk.chunk_id, "section": chunk.section, "text": chunk.text}
                                           for chunk in doc.chunks]}
    return detail


def kb_search(query: str, k: int = 5, category: str | None = None) -> KbSearchResponse:
    started = time.perf_counter()
    kb = get_kb()
    hits = kb.search(query or "", k=max(1, min(int(k or 5), 20)), category=category or None)
    return {"query": query or "", "method": METHOD, "total_chunks": int(kb.stats()["chunks"]),
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "results": [hit.as_result() for hit in hits]}  # type: ignore[typeddict-item]


# ---- deterministic recommendations -----------------------------------------------------


def recommend_interventions(context: PatientContext) -> list[RecommendedIntervention]:
    """Rule engine, never calls the LLM. Ordered urgent -> high -> routine, no duplicate type."""
    return json_safe(rules.recommend(context))


def summarize_plan(context: PatientContext, interventions: list[RecommendedIntervention]) -> dict[str, Any]:
    """{"summary", "rationale" (markdown with [C#]), "goals", "citations"} for a rules plan."""
    return json_safe(rules.summarize(context, interventions))


# ---- multi-agent pipeline --------------------------------------------------------------


def run_care_pipeline(context: PatientContext, *, language: Language = "en", on_step: StepCallback | None = None,
                      force_offline: bool = False, step_delay_ms: int = 0) -> CarePipelineResult:
    return run_pipeline(context, language=normalize_language(language), llm=get_llm(), on_step=on_step,
                        force_offline=force_offline, step_delay_ms=step_delay_ms)


# ---- single-shot generators ------------------------------------------------------------


def generate_discharge_summary(context: PatientContext, language: Language = "en", *,
                               reading_level: ReadingLevel = "simple",
                               force_offline: bool = False) -> DischargeSummaryDraft:
    llm = None if force_offline else get_llm()
    draft, _result, _error = discharge.generate(context, normalize_language(language),
                                                reading_level=reading_level, llm=llm)
    return json_safe(draft)


def rebuild_plain_text(draft: DischargeSummaryDraft) -> str:
    return discharge.rebuild_plain_text(draft)


def generate_reminder(context: PatientContext, *, channel: ReminderChannel, purpose: ReminderPurpose,
                      language: Language = "en", task: ContextTask | None = None,
                      force_offline: bool = False) -> ReminderDraft:
    llm = None if force_offline else get_llm()
    draft, _result, _error = reminders.generate(context, channel=channel, purpose=purpose,
                                                language=normalize_language(language), task=task, llm=llm)
    return json_safe(draft)


def chat(message: str, *, history: list[ChatTurn] | None = None, context: PatientContext | None = None,
         force_offline: bool = False) -> ChatResult:
    return json_safe(chat_engine.answer(message, history=history, context=context,
                                        llm=None if force_offline else get_llm()))


def chat_suggestions(context: PatientContext | None = None) -> list[str]:
    return chat_engine.starter_questions(context)


# ---- optional extras -------------------------------------------------------------------


def chat_stream(message: str, *, history: list[ChatTurn] | None = None, context: PatientContext | None = None,
                force_offline: bool = False) -> Iterator[dict[str, Any]]:
    """Streaming variant of ``chat`` for a Server-Sent Events endpoint. Yields
    ``{"type": "delta", "text": str}`` chunks, ``{"type": "reset"}`` if a partial live answer
    must be discarded (the offline answer follows), and finally ``{"type": "final", "result": ChatResult}``."""
    for kind, payload in chat_engine.stream_answer(message, history=history, context=context,
                                                   llm=None if force_offline else get_llm()):
        if kind == "delta":
            yield {"type": "delta", "text": payload}
        elif kind == "reset":
            yield {"type": "reset"}
        else:
            yield {"type": "final", "result": json_safe(payload)}


def readability(text: str, language: Language = "en") -> dict[str, Any]:
    """Reading-level estimate (Flesch-Kincaid for English, sentence length otherwise)."""
    return _readability(text, normalize_language(language))
