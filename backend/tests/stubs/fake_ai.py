"""TEST-ONLY stand-in for the app.ai.service facade (docs/INTERNAL_INTERFACES.md section 2).

Minimal deterministic implementations with the contract shapes. Never imported by application
code: tests inject this module through app.services.ai_adapter.use().
"""
from __future__ import annotations

from typing import Any, Mapping

from app.common import catalog
from app.contracts import AGENT_ORDER, LANGUAGES

NOW = "2026-01-01T00:00:00Z"
METHOD = "hybrid (BM25 + TF-IDF cosine, reciprocal rank fusion)"
SECTION_KEYS = ("why_in_hospital", "what_we_did", "medications", "self_care", "warning_signs", "appointments", "contacts")
DOCS = {
    "transitional-care": ("Transitional Care Protocol", "transitions",
                          "Call every high-risk patient within 48 hours of discharge and book a visit within 7 days."),
    "medication-reconciliation": ("Medication Reconciliation at Discharge", "medication",
                                  "Pharmacist reconciliation is required for patients on 10 or more medications."),
    "home-visit-criteria": ("Home Visit Criteria", "transitions",
                            "Offer a home visit within 72 hours to patients with two or more prior admissions."),
}
_BY_TIER = {
    "low": ["discharge_teach_back"],
    "moderate": ["discharge_teach_back", "followup_call_48h"],
    "high": ["medication_reconciliation", "followup_call_48h", "pcp_appointment_7d", "discharge_teach_back"],
    "critical": ["medication_reconciliation", "home_visit", "followup_call_series", "pcp_appointment_7d",
                 "discharge_teach_back"],
}
_DOC_FOR = {"medication_reconciliation": "medication-reconciliation", "home_visit": "home-visit-criteria"}
calls: dict[str, int] = {}


def _count(name: str) -> None:
    calls[name] = calls.get(name, 0) + 1


def _citation(doc_id: str, citation_id: str = "C1") -> dict[str, Any]:
    title, _, text = DOCS[doc_id]
    return {"id": citation_id, "doc_id": doc_id, "doc_title": title, "section": "Policy", "chunk_id": f"{doc_id}#1",
            "snippet": text, "score": 0.8}


def warm_up() -> None:
    _count("warm_up")


def llm_status() -> dict[str, Any]:
    return {"mode": "offline", "provider": "anthropic", "model": None, "key_present": False,
            "reason": "No ANTHROPIC_API_KEY found, using the offline rule and template engine",
            "offline_engine": "Test stub", "last_error": None, "last_checked_at": NOW}


def agent_roster() -> list[dict[str, Any]]:
    return [{"key": key, "name": key.replace("_", " ").title(), "role": f"{key} role", "description": "stub",
             "tools": ["kb_search"], "order": index} for index, key in enumerate(AGENT_ORDER)]


def kb_stats() -> dict[str, Any]:
    return {"documents": len(DOCS), "chunks": len(DOCS), "vocabulary": 120, "method": METHOD}


def kb_documents(category: str | None = None) -> list[dict[str, Any]]:
    return [{"doc_id": doc_id, "title": title, "category": doc_category, "tags": ["stub"], "summary": text,
             "source": "test stub", "chunk_count": 1, "word_count": len(text.split()), "updated_at": "2026-01-01"}
            for doc_id, (title, doc_category, text) in DOCS.items() if category in (None, doc_category)]


def kb_document(doc_id: str) -> dict[str, Any]:
    if doc_id not in DOCS:
        raise KeyError(doc_id)
    document = next(item for item in kb_documents() if item["doc_id"] == doc_id)
    return {**document, "content": f"# {document['title']}\n\n{document['summary']}",
            "chunks": [{"chunk_id": f"{doc_id}#1", "section": "Policy", "text": document["summary"]}]}


def kb_search(query: str, k: int = 5, category: str | None = None) -> dict[str, Any]:
    words = {word for word in query.lower().split() if len(word) > 3}
    results = []
    for doc_id, (title, doc_category, text) in DOCS.items():
        matched = sorted(word for word in words if word in text.lower() or word in title.lower())
        if matched and category in (None, doc_category):
            results.append({"chunk_id": f"{doc_id}#1", "doc_id": doc_id, "doc_title": title, "category": doc_category,
                            "section": "Policy", "text": text, "snippet": text, "score": min(1.0, 0.4 + 0.2 * len(matched)),
                            "bm25_score": float(len(matched)), "tfidf_score": 0.3, "matched_terms": matched})
    results.sort(key=lambda item: -item["score"])
    return {"query": query, "method": METHOD, "total_chunks": len(DOCS), "duration_ms": 1, "results": results[:k]}


def recommend_interventions(context: Mapping[str, Any]) -> list[dict[str, Any]]:
    _count("recommend_interventions")
    tier = context["risk"]["effective_tier"]
    drivers = [driver["feature"] for driver in context["risk"]["drivers"][:2]]
    result = []
    for key in _BY_TIER[tier]:
        item = catalog.CATALOG_BY_TYPE[key]
        result.append({
            "type": key, "title": item["label"], "description": item["description"],
            # Every intervention deliberately uses the local id C1: the backend must unify the ids.
            "rationale": f"{tier.capitalize()} risk patient: {item['label'].lower()} is indicated [C1].",
            "priority": "urgent" if tier == "critical" and key in ("home_visit", "medication_reconciliation") else
                        "high" if tier in ("high", "critical") else "routine",
            "linked_drivers": drivers, "owner_role": item["owner_role"],
            "due_in_days": min(item["schedule_offsets_days"]),
            "citations": [_citation(_DOC_FOR.get(key, "transitional-care"))], "source": "rules",
        })
    return result


def summarize_plan(context: Mapping[str, Any], interventions: list[dict[str, Any]]) -> dict[str, Any]:
    tier = context["risk"]["effective_tier"]
    return {"summary": f"{tier.capitalize()} readmission risk; {len(interventions)} interventions proposed.",
            "rationale": "Structured transitional care reduces avoidable readmissions [C1].",
            "goals": ["No unplanned readmission within 30 days"], "citations": [_citation("transitional-care")]}


def generate_discharge_summary(context: Mapping[str, Any], language: str = "en", *, reading_level: str = "simple",
                               force_offline: bool = False) -> dict[str, Any]:
    _count("generate_discharge_summary")
    name = context["patient"]["first_name"]
    sections = [{"key": key, "heading": key.replace("_", " ").capitalize(), "body": f"Text about {key}.",
                 "items": ["Call us if you feel worse"] if key == "warning_signs" else []} for key in SECTION_KEYS]
    draft: dict[str, Any] = {
        "language": language, "language_name": LANGUAGES[language], "reading_level": reading_level,
        "title": "Your going-home plan", "greeting": f"Dear {name},", "sections": sections,
        "medications": [{"name": med["name"], "instruction": "Take as written on your prescription.", "status": med["status"]}
                        for med in context["medications"]],
        "warning_signs": ["Call us if you feel worse"], "clinician_summary": "Stub clinical summary.",
        "citations": [_citation("transitional-care")], "mode": "offline", "model": None,
        "translation_method": "none" if language == "en" else "template_phrasebook",
        "disclaimer": "Draft. Final only after your doctor has reviewed it.", "generated_at": NOW,
    }
    draft["plain_text"] = rebuild_plain_text(draft)
    return draft


def rebuild_plain_text(draft: Mapping[str, Any]) -> str:
    lines = [str(draft["title"]).upper(), "", str(draft["greeting"]), ""]
    for section in draft["sections"]:
        lines += [section["heading"], section["body"], *[f"- {item}" for item in section["items"]], ""]
    lines += [f"* {med['name']}: {med['instruction']}" for med in draft["medications"]]
    return "\n".join([*lines, "", str(draft["disclaimer"])])


def generate_reminder(context: Mapping[str, Any], *, channel: str, purpose: str, language: str = "en",
                      task: Mapping[str, Any] | None = None, force_offline: bool = False) -> dict[str, Any]:
    _count("generate_reminder")
    care_team = context["care_team"]
    body = (f"Hello {context['patient']['first_name']}, this is {care_team['hospital_name']}. "
            f"[{purpose}] Questions? Call {care_team['callback_phone']}.")
    return {"channel": channel, "purpose": purpose, "language": language,
            "subject": "A message from your care team" if channel == "email" else None, "body": body,
            "send_offset_days": 1 if task is None else None, "related_task_type": task["type"] if task else None,
            "mode": "offline", "model": None, "generated_at": NOW}


def chat(message: str, *, history: list[dict[str, Any]] | None = None, context: Mapping[str, Any] | None = None,
         force_offline: bool = False) -> dict[str, Any]:
    _count("chat")
    hits = kb_search(message, k=2)["results"]
    grounded = bool(hits) or context is not None
    citations = [{"id": f"C{index}", "doc_id": hit["doc_id"], "doc_title": hit["doc_title"], "section": hit["section"],
                  "chunk_id": hit["chunk_id"], "snippet": hit["snippet"], "score": hit["score"]}
                 for index, hit in enumerate(hits, start=1)]
    if grounded:
        prefix = f"For {context['patient']['name']}: " if context else ""
        body = " ".join(f"{hit['text']} [C{index}]" for index, hit in enumerate(hits, start=1))
        if not body and context:
            body = f"risk tier is {context['risk']['effective_tier']}."
        answer = prefix + body
    else:
        answer = "I could not find guidance on that in the knowledge base."
    return {"answer": answer, "citations": citations, "mode": "offline", "model": None,
            "used_patient_context": context is not None, "suggested_questions": ["What next?", "Why?", "When?"],
            "grounded": grounded, "duration_ms": 2, "tokens": None}


def chat_suggestions(context: Mapping[str, Any] | None = None) -> list[str]:
    base = ["What should the 48-hour call cover?", "Who needs a home visit?", "When is reconciliation mandatory?",
            "What are the heart failure warning signs?"]
    return ([f"Why is {context['patient']['first_name']} high risk?"] + base) if context else base


def run_care_pipeline(context: Mapping[str, Any], *, language: str = "en", on_step: Any = None,
                      force_offline: bool = False, step_delay_ms: int = 0) -> dict[str, Any]:
    _count("run_care_pipeline")
    if context["patient"]["first_name"] == "FailPipeline":
        raise RuntimeError("simulated pipeline failure")
    steps: list[dict[str, Any]] = []
    for index, agent in enumerate((*AGENT_ORDER, "orchestrator")):
        step = {"index": index, "agent": agent, "agent_name": agent.replace("_", " ").title(), "role": f"{agent} role",
                "status": "running", "input_summary": f"input for {agent}", "output_summary": "", "output": None,
                "citations": [], "tools_used": [], "mode": "offline", "model": None, "started_at": NOW,
                "completed_at": None, "duration_ms": None, "tokens": None, "error": None}
        if on_step:
            on_step({"event": "step_started", "step": dict(step)})
        step.update(status="completed", output_summary=f"{agent} done", output={"ok": True}, completed_at=NOW,
                    duration_ms=3, citations=[_citation("transitional-care")] if agent == "evidence_retriever" else [],
                    tools_used=[{"name": "kb_search", "args_summary": "1 query", "result_summary": "1 chunk"}])
        if on_step:
            on_step({"event": "step_completed", "step": dict(step)})
        steps.append(step)
    interventions = [{**item, "source": "agent"} for item in recommend_interventions(context)]
    union = {"C1": _citation("transitional-care", "C1"), "C2": _citation("medication-reconciliation", "C2"),
             "C3": _citation("home-visit-criteria", "C3")}
    for item in interventions:
        doc_id = _DOC_FOR.get(item["type"], "transitional-care")
        citation_id = next(key for key, value in union.items() if value["doc_id"] == doc_id)
        item["citations"] = [union[citation_id]]
        item["rationale"] = item["rationale"].replace("[C1]", f"[{citation_id}]")
    summary = generate_discharge_summary(context, language)
    return {
        "mode": "offline", "model": None, "started_at": NOW, "completed_at": NOW, "duration_ms": 30, "steps": steps,
        "risk_narrative": f"**{context['risk']['effective_tier'].capitalize()} risk.**",
        "plan": {"summary": "Agent plan summary.", "rationale": "Agent rationale [C1].",
                 "goals": ["No unplanned readmission within 30 days"], "interventions": interventions},
        "medication_review": {"summary": "No issues.", "findings": [], "reconciliation_required": False},
        "discharge_summary": summary,
        "followup_schedule": [{"intervention_type": item["type"], "title": item["title"], "owner_role": item["owner_role"],
                               "due_in_days": item["due_in_days"], "channel": "phone"} for item in interventions],
        "reminders": [generate_reminder(context, channel="sms", purpose="followup_call_notice", language=language),
                      generate_reminder(context, channel="whatsapp", purpose="wellness_check", language=language)],
        "critic": {"verdict": "pass", "summary": "All checks passed.", "findings": [],
                   "checks_run": ["citations_present", "no_dose_instructions"], "revised": False},
        "citations": list(union.values()), "usage": {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0},
    }
