"""The ONE place where the backend touches the AI package (docs/INTERNAL_INTERFACES.md section 2).

Only the public facade `app.ai.service` is used. It is imported lazily; tests may inject a
stand-in with `use(...)`.
"""
from __future__ import annotations

import importlib
from typing import Any, Callable, Mapping

from app.services import util
from app.services.errors import AiUnavailable, NotFound

_service: Any = None

HYBRID_METHOD = "hybrid (BM25 + TF-IDF cosine, reciprocal rank fusion)"


def use(service: Any = None) -> None:
    """Inject a replacement facade (tests only). `use()` restores the real one."""
    global _service
    _service = service


def service() -> Any:
    global _service
    if _service is None:
        try:
            _service = importlib.import_module("app.ai.service")
        except ImportError as exc:
            raise AiUnavailable(f"The AI layer is not installed (app.ai.service): {exc}") from exc
    return _service


def is_available() -> bool:
    try:
        service()
        return True
    except AiUnavailable:
        return False


def warm_up() -> None:
    service().warm_up()


def llm_status() -> dict[str, Any]:
    try:
        return dict(service().llm_status())
    except AiUnavailable as exc:
        return {
            "mode": "offline", "provider": "anthropic", "model": None, "key_present": False,
            "reason": exc.message, "offline_engine": "unavailable", "last_error": exc.message,
            "last_checked_at": util.now_iso(),
        }


def agent_roster() -> list[dict[str, Any]]:
    return list(service().agent_roster())


def kb_stats() -> dict[str, Any]:
    try:
        return dict(service().kb_stats())
    except AiUnavailable:
        return {"documents": 0, "chunks": 0, "vocabulary": 0, "method": HYBRID_METHOD}


def kb_documents(category: str | None = None) -> list[dict[str, Any]]:
    return list(service().kb_documents(category))


def kb_document(doc_id: str) -> dict[str, Any]:
    try:
        return dict(service().kb_document(doc_id))
    except KeyError as exc:
        raise NotFound(f"Knowledge-base document '{doc_id}' not found") from exc


def kb_search(query: str, k: int = 5, category: str | None = None) -> dict[str, Any]:
    return dict(service().kb_search(query, k=k, category=category))


def recommend_interventions(context: Mapping[str, Any]) -> list[dict[str, Any]]:
    return list(service().recommend_interventions(context))


def summarize_plan(context: Mapping[str, Any], interventions: list[dict[str, Any]]) -> dict[str, Any]:
    return dict(service().summarize_plan(context, interventions))


def run_care_pipeline(
    context: Mapping[str, Any], *, language: str = "en", on_step: Callable[[dict[str, Any]], None] | None = None,
    force_offline: bool = False, step_delay_ms: int = 0,
) -> dict[str, Any]:
    return service().run_care_pipeline(context, language=language, on_step=on_step,
                                       force_offline=force_offline, step_delay_ms=step_delay_ms)


def generate_discharge_summary(
    context: Mapping[str, Any], language: str = "en", *, reading_level: str = "simple", force_offline: bool = False,
) -> dict[str, Any]:
    return dict(service().generate_discharge_summary(context, language, reading_level=reading_level,
                                                     force_offline=force_offline))


def rebuild_plain_text(draft: Mapping[str, Any]) -> str:
    return str(service().rebuild_plain_text(draft))


def generate_reminder(
    context: Mapping[str, Any], *, channel: str, purpose: str, language: str = "en",
    task: Mapping[str, Any] | None = None, force_offline: bool = False,
) -> dict[str, Any]:
    return dict(service().generate_reminder(context, channel=channel, purpose=purpose, language=language,
                                            task=task, force_offline=force_offline))


def chat(
    message: str, *, history: list[dict[str, Any]] | None = None, context: Mapping[str, Any] | None = None,
    force_offline: bool = False,
) -> dict[str, Any]:
    return dict(service().chat(message, history=history, context=context, force_offline=force_offline))


def chat_suggestions(context: Mapping[str, Any] | None = None) -> list[str]:
    return list(service().chat_suggestions(context))
