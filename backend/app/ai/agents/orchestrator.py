"""Supervisor of the multi-agent care pipeline.

Sequencing (independent agents run concurrently on a thread pool)::

    orchestrator (plan of work)
      -> [ risk_analyst | evidence_retriever ]
      -> intervention_planner
      -> [ medication_safety | discharge_writer | followup_coordinator ]
      -> safety_critic  --needs_revision-->  intervention_planner (revision) -> safety_critic (re-check)
      -> orchestrator (final assembly)

Shared state lives on a ``Blackboard``. Agents running on worker threads return an ``Outcome``
with an uncommitted payload; the supervisor commits payloads, numbers citations and emits step
events on the calling thread, strictly in step order (the backend's callback writes to a
thread-bound SQLite connection). Every LLM-capable agent has a deterministic offline twin; a
failed live step falls back to it and the step is recorded with ``mode = "offline"`` and the
error.
"""
from __future__ import annotations

import json
import logging
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from app.ai import clinical as cx
from app.ai import discharge, prompts, reminders
from app.ai.agents import critic as critic_checks
from app.ai.agents.roster import info
from app.ai.i18n import language_name, normalize_language
from app.ai.llm import LlmClient, LlmResult, ToolSpec
from app.ai.offline import meds, narrative, rules
from app.ai.rag import RETRIEVAL_FLOOR, CitationBook, Hit, get_kb
from app.ai.rag.citations import strip_markers
from app.ai.util import extract_json, find_dose_instructions, join_list, json_safe, now_iso, plural, truncate
from app.common.catalog import CATALOG_BY_TYPE, INTERVENTION_CATALOG
from app.contracts import (DRIVER_FEATURES, AgentStep, CarePipelineResult, CriticReport, DischargeSummaryDraft,
                           MedicationReview, PatientContext, RecommendedIntervention, ReminderDraft, ScheduleItem,
                           StepCallback, ToolCall)

log = logging.getLogger(__name__)

LLM_CAPABLE = ("risk_analyst", "evidence_retriever", "intervention_planner", "medication_safety",
               "discharge_writer", "followup_coordinator", "safety_critic")
PRIORITIES = ("urgent", "high", "routine")


@dataclass
class Outcome:
    """What one agent run produced. ``payload`` is committed to the blackboard by the supervisor."""

    payload: Any = None
    tools: list[ToolCall] = field(default_factory=list)
    mode: str = "offline"
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    llm_calls: int = 0
    error: str | None = None
    status: str = "completed"
    duration_ms: int = 0

    def add_usage(self, result: LlmResult | None) -> None:
        if result is None:
            return
        self.input_tokens += result.input_tokens
        self.output_tokens += result.output_tokens
        self.llm_calls += max(1, result.llm_calls)
        self.model = result.model or self.model
        self.tools += list(result.tool_calls)


@dataclass
class Blackboard:
    context: PatientContext
    language: str
    llm: LlmClient
    live: bool
    book: CitationBook = field(default_factory=CitationBook)
    analysis: dict[str, Any] = field(default_factory=dict)
    risk_narrative: str = ""
    hits: list[Hit] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    interventions: list[RecommendedIntervention] = field(default_factory=list)
    plan_header: dict[str, Any] = field(default_factory=dict)
    medication_review: MedicationReview | None = None
    summary: DischargeSummaryDraft | None = None
    schedule: list[ScheduleItem] = field(default_factory=list)
    reminder_drafts: list[ReminderDraft] = field(default_factory=list)
    critic_findings: list[dict[str, Any]] = field(default_factory=list)
    critic: CriticReport | None = None
    acknowledged: set[str] = field(default_factory=set)
    usage: dict[str, int] = field(default_factory=lambda: {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0})
    modes: dict[str, str] = field(default_factory=dict)


# ======================================================================================
# Evidence queries (query expansion from the patient's risk drivers)
# ======================================================================================

_DRIVER_QUERIES = {
    "number_inpatient": "frequent prior admissions enhanced care management follow-up call series",
    "number_emergency": "frequent emergency visits follow-up call series single coordinator",
    "number_outpatient": "handover to primary care shared care plan",
    "num_medications": "polypharmacy mandatory pharmacist medication reconciliation before discharge",
    "med_change": "regimen change during the stay medication review call day 5 explaining changes",
    "insulin": "insulin dose change teach-back session risk of low blood sugar after discharge",
    "a1c_result": "HbA1c above 8 percent poor glycemic control actions education follow-up",
    "max_glu_serum": "serum glucose above 300 marked hyperglycemia follow-up",
    "time_in_hospital": "long hospital stay bring the first visit forward discharge readiness",
    "discharge_disposition": "going home support home health referral home visit criteria",
    "age_band": "older adults fall-risk assessment frailty home safety",
    "number_diagnoses": "complex admission primary care visit within 7 days",
    "diabetes_med": "diabetes survival skills before discharge medicines supplies",
    "payer_code": "cost of medicines no insurance social work referral",
    "admission_type": "emergency admission first 72 hours at home early contact",
    "admission_source": "emergency admission first 72 hours at home early contact",
}
_CONDITION_QUERIES = {
    "heart_failure": "heart failure discharge daily weight warning signs follow-up cardiology",
    "heart_attack": "heart discharge cardiology follow-up warning signs chest pain",
    "heart_disease": "cardiology follow-up within 14 days warning signs breathlessness",
    "copd": "COPD discharge inhaler technique action plan follow-up pulmonology",
    "pneumonia": "after pneumonia recovery warning signs follow-up chest X-ray",
    "breathing": "respiratory discharge inhaler technique warning signs follow-up",
    "diabetes": "diabetes discharge education sick-day rules glucose monitoring",
    "kidney": "chronic kidney disease medicines review kidney function warning signs nephrology",
    "injury": "after a fracture or surgery fall risk wound warning signs",
    "bone_joint": "fall-risk assessment mobility home safety plan physiotherapy",
    "wound": "wound warning signs after surgery follow-up",
    "stroke": "red flag symptoms signs of a stroke emergency fall risk",
}


def evidence_queries(context: PatientContext) -> list[str]:
    queries: list[str] = []
    for drv in cx.increasing_drivers(context)[:5]:
        feature = drv["feature"]
        if feature == "oral_diabetes_meds":
            queries.append("sulfonylureas in older adults prolonged low blood sugar" if cx.on_sulfonylurea(context)
                           else "diabetes medicines changed explaining changes to the patient")
        elif feature in ("primary_diagnosis", "secondary_diagnoses", "medical_specialty"):
            continue                                      # covered by the condition queries below
        elif feature in _DRIVER_QUERIES:
            queries.append(_DRIVER_QUERIES[feature])
    for cond in cx.conditions(context)[:3]:
        if cond in _CONDITION_QUERIES:
            queries.append(_CONDITION_QUERIES[cond])
    names = cx.med_names(context)
    if cx.has_condition(context, "kidney") and any(n in cx.METFORMIN_CONTAINING for n in names):
        queries.append("metformin review when kidney function is reduced eGFR")
    if cx.has_condition(context, "heart_failure") and any(n in cx.THIAZOLIDINEDIONES for n in names):
        queries.append("glitazone fluid retention heart failure prescriber review")
    if cx.flag(context, "lives_alone") or cx.flag(context, "no_caregiver"):
        queries.append("lives alone no caregiver nurse home visit social work referral")
    if cx.flag(context, "transport_barrier"):
        queries.append("transport barrier follow-up appointments practical solutions")
    if cx.flag(context, "non_english_speaker"):
        queries.append("preferred language interpreter teach-back written instructions")
    if cx.flag(context, "ama_discharge"):
        queries.append("discharge against medical advice early call social work")
    queries.append(f"{cx.tier(context)} risk transitional care intensity by risk tier")
    queries.append("structured follow-up phone call within 48 hours call structure")
    return list(dict.fromkeys(queries))[:10]


# ======================================================================================
# Agents (each returns an Outcome; none of them numbers citations)
# ======================================================================================


def _risk_offline(bb: Blackboard) -> Outcome:
    return Outcome(payload={"analysis": narrative.analyse(bb.context), "narrative": narrative.narrative(bb.context)},
                   tools=[_tool("risk_drivers", f"top {len(cx.drivers(bb.context))}",
                                f"{len(cx.increasing_drivers(bb.context))} increasing, "
                                f"{len(cx.decreasing_drivers(bb.context))} decreasing")])


def _risk_live(bb: Blackboard) -> Outcome:
    features = {d["feature"] for d in cx.drivers(bb.context)}

    def validate(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or len(str(data.get("narrative") or "")) < 40:
            raise ValueError("missing narrative")
        if find_dose_instructions(str(data["narrative"])):
            raise ValueError("narrative contains dose wording")
        return data

    user = prompts.patient_block(bb.context, include_plan=False) + "\n\nWrite the risk analysis now."
    data, result = bb.llm.complete_json(prompts.RISK_ANALYST, user, effort="low", validate=validate)
    analysis = narrative.analyse(bb.context)
    for key in ("modifiable_drivers", "fixed_drivers"):
        listed = [f for f in (data.get(key) or []) if f in features]
        if listed:
            analysis[key] = listed
    analysis["key_points"] = [truncate(str(point), 200) for point in (data.get("key_points") or [])[:4]]
    text = strip_markers(str(data["narrative"])).strip()
    text += "\n\nDrivers are associations in historical data, not causes. A clinician must review the flag and the plan."
    out = _risk_offline(bb)
    out.payload = {"analysis": analysis, "narrative": text}
    out.mode = "live"
    out.add_usage(result)
    return out


def _evidence_offline(bb: Blackboard) -> Outcome:
    queries = evidence_queries(bb.context)
    hits = [hit for hit in get_kb().multi_search(queries, k=3, limit=12) if hit.score >= RETRIEVAL_FLOOR][:10]
    return Outcome(payload={"queries": queries, "hits": hits, "reranked": False},
                   tools=[_tool("kb_search", f"{len(queries)} queries, k=3", f"{len(hits)} unique passages")])


def _evidence_live(bb: Blackboard) -> Outcome:
    out = _evidence_offline(bb)
    hits: list[Hit] = out.payload["hits"]
    if len(hits) < 3:
        return out
    listing = "\n".join(f"[{i}] {hit.doc_title} > {hit.section}: {hit.snippet}" for i, hit in enumerate(hits, start=1))
    drivers = join_list([f"{d['label']} ({d['value']})" for d in cx.increasing_drivers(bb.context)[:5]])
    user = (f"Information need: guidance for a transitional-care plan for this patient: {cx.describe_patient(bb.context)}. "
            f"Risk tier {cx.tier(bb.context)}; leading drivers: {drivers}.\n\n<passages>\n{listing}\n</passages>")

    def validate(data: Any) -> list[int]:
        if not isinstance(data, list):
            raise ValueError("expected a JSON array")
        order = [int(n) for n in data if isinstance(n, (int, float)) and 1 <= int(n) <= len(hits)]
        if not order:
            raise ValueError("no valid candidate numbers")
        return list(dict.fromkeys(order))

    order, result = bb.llm.complete_json(prompts.RERANKER, user, fast=True, effort="low", validate=validate)
    ranked = [hits[n - 1] for n in order]
    ranked += [hit for hit in hits if hit not in ranked][: max(0, 6 - len(ranked))]     # never fewer than 6
    out.payload = {"queries": out.payload["queries"], "hits": ranked, "reranked": True}
    out.tools.append(_tool("llm_rerank", f"{len(hits)} candidates", f"{len(order)} judged relevant"))
    out.mode = "live"
    out.add_usage(result)
    return out


def _planner_offline(bb: Blackboard) -> Outcome:
    drafts = rules.draft_interventions(bb.context, bb.book)
    return Outcome(payload={"drafts": drafts, "header": None},
                   tools=[_tool("catalog_lookup", f"{len(INTERVENTION_CATALOG)} intervention types",
                                f"{len(drafts)} matched by rules"),
                          _tool("kb_search", f"{len(drafts)} targeted queries", "1 supporting passage each")])


def _planner_live(bb: Blackboard) -> Outcome:
    """Runs alone in its stage, so it may number citations directly."""
    context, book = bb.context, bb.book
    candidates = rules.finalize(rules.draft_interventions(context, book), book)
    flags = set((context.get("flags") or {}).keys())

    def kb_search(query: str) -> list[dict[str, Any]]:
        found = [hit for hit in get_kb().search(str(query), k=4) if hit.score >= RETRIEVAL_FLOOR]
        return [{"id": book.id_for(hit), "source": f"{hit.doc_title} > {hit.section}", "text": hit.text} for hit in found]

    def catalog_lookup(type: str) -> dict[str, Any]:  # noqa: A002 - name is part of the tool schema
        item = CATALOG_BY_TYPE.get(str(type))
        return dict(item) if item else {"error": f"unknown type {type}", "valid_types": list(CATALOG_BY_TYPE)}

    tools = [
        ToolSpec("kb_search", "Search the hospital knowledge base of transitional-care protocols. Returns passages "
                 "with citation ids you can cite as [C#]. Use it when the passages you were given do not cover a need.",
                 {"type": "object", "properties": {"query": {"type": "string", "description": "Plain-language search query"}},
                  "required": ["query"], "additionalProperties": False}, kb_search),
        ToolSpec("catalog_lookup", "Look up one intervention type in the catalog: owner role, schedule, description.",
                 {"type": "object", "properties": {"type": {"type": "string", "description": "Catalog key"}},
                  "required": ["type"], "additionalProperties": False}, catalog_lookup),
    ]
    user = "\n\n".join([
        prompts.patient_block(context),
        "<draft>\nRisk analysis:\n" + bb.risk_narrative + "\n\nRule-based candidates:\n"
        + json.dumps([{k: c[k] for k in ("type", "title", "priority", "rationale", "linked_drivers", "due_in_days")}
                      for c in candidates], ensure_ascii=False, indent=1) + "\n</draft>",
        prompts.catalog_block(),
        prompts.passages_block(book.numbered_hits(), limit=12),
        "Produce the plan now.",
    ])
    result = bb.llm.run_tools(prompts.INTERVENTION_PLANNER, user, tools, effort="medium")
    data = extract_json(result.text)
    if not isinstance(data, dict) or not isinstance(data.get("interventions"), list):
        raise ValueError("planner reply has no interventions list")
    by_type = {c["type"]: c for c in candidates}
    interventions: list[RecommendedIntervention] = []
    for raw in data["interventions"]:
        if not isinstance(raw, dict) or raw.get("type") not in CATALOG_BY_TYPE:
            continue
        item_type = str(raw["type"])
        if any(i["type"] == item_type for i in interventions):
            continue
        catalog_item = CATALOG_BY_TYPE[item_type]
        fallback = by_type.get(item_type)
        rationale = book.strip_unknown(str(raw.get("rationale") or "")).strip()
        if not rationale:
            continue
        if not book.cited(rationale):                     # every recommendation must be grounded
            if fallback and fallback["citations"]:
                rationale = f"{rationale.rstrip('.')} [{fallback['citations'][0]['id']}]."
            else:
                hits = [h for h in get_kb().search(" ".join(catalog_item["kb_tags"]) + " " + catalog_item["label"], k=1)
                        if h.score >= RETRIEVAL_FLOOR]
                if hits:
                    rationale = f"{rationale.rstrip('.')} [{book.id_for(hits[0])}]."
        try:
            due = int(raw.get("due_in_days"))
        except (TypeError, ValueError):
            due = int(catalog_item["schedule_offsets_days"][0])
        priority = raw.get("priority") if raw.get("priority") in PRIORITIES else (fallback or {}).get("priority", "routine")
        linked = [str(k) for k in (raw.get("linked_drivers") or []) if k in DRIVER_FEATURES or k in flags]
        description = str(raw.get("description") or catalog_item["description"]).strip()
        if find_dose_instructions(f"{description} {rationale}"):
            raise ValueError("planner text contains dose wording")
        interventions.append({
            "type": item_type, "title": truncate(str(raw.get("title") or catalog_item["label"]), 90),
            "description": description, "rationale": rationale, "priority": priority,
            "linked_drivers": list(dict.fromkeys(linked)), "owner_role": catalog_item["owner_role"],
            "due_in_days": max(0, min(30, due)), "citations": book.cited(rationale), "source": "agent"})
    if not interventions:
        raise ValueError("planner returned no usable interventions")
    rules.link_drivers(interventions, context)
    interventions = rules.sort_interventions(interventions)
    header = {
        "summary": strip_markers(str(data.get("summary") or "")).strip(),
        "rationale": book.strip_unknown(str(data.get("rationale") or "")).strip(),
        "goals": [truncate(str(g), 160) for g in (data.get("goals") or []) if str(g).strip()][:6],
    }
    out = Outcome(payload={"final": interventions, "header": header}, mode="live")
    out.add_usage(result)
    if not any(tool["name"] == "catalog_lookup" for tool in out.tools):
        out.tools.insert(0, _tool("catalog_lookup", f"{len(INTERVENTION_CATALOG)} intervention types in the prompt",
                                  f"{len(interventions)} selected"))
    return out


def _meds_offline(bb: Blackboard) -> Outcome:
    review = meds.draft_review(bb.context, bb.book)
    return Outcome(payload=review, tools=[
        _tool("med_rules", f"{len(bb.context.get('medications') or [])} recorded medicines, "
              f"{bb.context['features'].get('num_medications')} total", f"{len(review['findings'])} findings"),
        _tool("kb_search", "one query per finding", "supporting passages attached")])


def _meds_live(bb: Blackboard) -> Outcome:
    base = meds.draft_review(bb.context, bb.book)                      # markers, resolved by the supervisor
    rule_findings = [{"severity": f["severity"], "medication": f["medication"], "issue": f["issue"],
                      "recommendation": strip_markers(f["recommendation"])} for f in base["findings"]]
    user = "\n\n".join([
        prompts.patient_block(bb.context, include_plan=False),
        "<draft>\nDeterministic rule findings:\n" + json.dumps(rule_findings, ensure_ascii=False, indent=1) + "\n</draft>",
        prompts.passages_block(bb.book.numbered_hits(), limit=10),
        "Write the medication safety review now.",
    ])

    def validate(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
            raise ValueError("missing findings")
        text = json.dumps(data, ensure_ascii=False)
        if find_dose_instructions(text):
            raise ValueError("review contains dose wording")
        return data

    data, result = bb.llm.complete_json(prompts.MEDICATION_SAFETY, user, effort="medium", validate=validate)
    marker_by_med = {f["medication"]: " ".join(_markers_in(f["recommendation"])) for f in base["findings"]}
    findings = []
    for raw in data["findings"][:8]:
        if not isinstance(raw, dict) or not str(raw.get("issue") or "").strip():
            continue
        recommendation = bb.book.strip_unknown(str(raw.get("recommendation") or "")).strip()
        medication = str(raw.get("medication") or "regimen")
        if "[C" not in recommendation and marker_by_med.get(medication):
            recommendation = f"{recommendation} {marker_by_med[medication]}"
        findings.append({"severity": raw.get("severity") if raw.get("severity") in ("info", "caution", "warning") else "info",
                         "medication": medication, "issue": str(raw["issue"]).strip(),
                         "recommendation": recommendation, "citations": []})
    if not findings:
        findings = base["findings"]
    findings.sort(key=lambda f: meds.SEVERITY_RANK[f["severity"]])
    review: MedicationReview = {
        "summary": strip_markers(str(data.get("summary") or base["summary"])).strip(), "findings": findings,
        "reconciliation_required": bool(data.get("reconciliation_required", base["reconciliation_required"]))
        or base["reconciliation_required"]}
    out = _meds_offline(bb)
    out.payload = review
    out.mode = "live"
    out.add_usage(result)
    return out


def _markers_in(text: str) -> list[str]:
    from app.ai.rag.citations import MARKER_RE

    return [f"[[{chunk_id}]]" for chunk_id in MARKER_RE.findall(text or "")]


def _writer(bb: Blackboard) -> Outcome:
    draft, result, error = discharge.compose(bb.context, bb.language, "simple", bb.llm if bb.live else None,
                                             bb.book, [dict(i) for i in bb.interventions])
    out = Outcome(payload=draft, mode=str(draft["mode"]), error=error and f"Live step failed, offline engine used: {error}")
    out.add_usage(result)
    out.tools = [_tool("kb_search", "condition-specific discharge guidance", "passages for warning signs and teaching")]
    if draft["mode"] == "offline":
        out.tools.append(_tool("phrasebook", f"{language_name(bb.language)} phrase table",
                               "7 sections composed from pre-translated phrases"))
    return out


def build_schedule(interventions: list[RecommendedIntervention]) -> list[ScheduleItem]:
    schedule: list[ScheduleItem] = []
    for item in interventions:
        catalog_item = CATALOG_BY_TYPE.get(item["type"])
        offsets = list(catalog_item["schedule_offsets_days"]) if catalog_item else [item["due_in_days"]]
        if catalog_item and len(offsets) == 1:
            offsets = [item["due_in_days"]]
        for offset in offsets:
            title = item["title"] if len(offsets) == 1 else f"{item['title']}: day {offset}"
            schedule.append({"intervention_type": item["type"], "title": title, "owner_role": item["owner_role"],
                             "due_in_days": int(offset), "channel": catalog_item["channel"] if catalog_item else "internal"})
    return sorted(schedule, key=lambda s: (s["due_in_days"], s["title"]))


def _followup(bb: Blackboard) -> Outcome:
    schedule = build_schedule(bb.interventions)
    out = Outcome(tools=[_tool("catalog_lookup", f"{len(bb.interventions)} interventions",
                               f"{len(schedule)} scheduled tasks")])
    drafts: list[ReminderDraft] = []
    errors: list[str] = []
    for channel, purpose, offset, task_type in reminders.plan_reminders(bb.context, [dict(i) for i in bb.interventions]):
        draft, result, error = reminders.generate(bb.context, channel=channel, purpose=purpose, language=bb.language,
                                                  llm=bb.llm if bb.live else None)
        draft["send_offset_days"] = offset
        draft["related_task_type"] = None if task_type == "custom" else task_type
        drafts.append(draft)
        out.add_usage(result)
        if error:
            errors.append(error)
    live_count = sum(1 for draft in drafts if draft["mode"] == "live")
    out.mode = "live" if bb.live and drafts and live_count == len(drafts) else "offline"
    if errors:
        out.error = f"{len(errors)} reminder(s) fell back to the offline templates: {errors[0]}"
    out.tools.append(_tool("reminder_templates", f"{len(drafts)} drafts in {language_name(bb.language)}",
                           join_list([f"{d['channel']} {d['purpose']}" for d in drafts])))
    out.payload = {"schedule": schedule, "reminders": drafts}
    return out


def _critic_llm(bb: Blackboard, findings: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], LlmResult]:
    package = {
        "plan": [{k: i[k] for k in ("type", "title", "priority", "rationale", "linked_drivers")} for i in bb.interventions],
        "medication_review": bb.medication_review,
        "patient_document": discharge.patient_text(bb.summary) if bb.summary else "",
        "reminders": [{"channel": d["channel"], "purpose": d["purpose"], "body": d["body"]} for d in bb.reminder_drafts],
        "deterministic_findings": [{k: f[k] for k in ("severity", "category", "message")} for f in findings],
    }
    user = "\n\n".join([
        prompts.patient_block(bb.context, include_plan=False),
        "<draft>\n" + json.dumps(json_safe(package), ensure_ascii=False, indent=1) + "\n</draft>",
        prompts.passages_block(bb.book.numbered_hits(), limit=8),
        "Review the draft package now.",
    ])

    def validate(data: Any) -> list[dict[str, Any]]:
        if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
            raise ValueError("missing findings")
        out: list[dict[str, Any]] = []
        for raw in data["findings"][:5]:
            if not isinstance(raw, dict) or not str(raw.get("message") or "").strip():
                continue
            severity = raw.get("severity") if raw.get("severity") in ("info", "warning") else "warning"
            category = raw.get("category") if raw.get("category") in (
                "safety", "completeness", "grounding", "consistency", "readability", "policy") else "safety"
            out.append({"severity": severity, "category": category, "message": truncate(str(raw["message"]), 400),
                        "recommendation": truncate(str(raw.get("recommendation") or "Review before approval."), 300),
                        "check": "llm_qualitative_review"})
        return out

    return bb.llm.complete_json(prompts.SAFETY_CRITIC, user, effort="medium", validate=validate)


def _tool(name: str, args: str, result: str) -> ToolCall:
    return {"name": name, "args_summary": args, "result_summary": result}


# ======================================================================================
# Supervisor
# ======================================================================================


class Pipeline:
    def __init__(self, context: PatientContext, *, language: str, llm: LlmClient, on_step: StepCallback | None,
                 force_offline: bool, step_delay_ms: int) -> None:
        live = llm.live and not force_offline
        self.bb = Blackboard(context=context, language=normalize_language(language), llm=llm, live=live)
        self.on_step = on_step
        self.delay = max(0, int(step_delay_ms)) / 1000.0
        self.steps: list[AgentStep] = []
        self.model = llm.model if live else None

    # ---- step plumbing ---------------------------------------------------------------------
    def _emit(self, event: str, step: AgentStep) -> None:
        if self.on_step is None:
            return
        try:
            self.on_step({"event": event, "step": json_safe(step)})  # type: ignore[typeddict-item]
        except Exception as exc:                      # a broken listener must never stop the run
            log.warning("on_step callback raised: %s", exc)

    def _begin(self, key: str, input_summary: str, *, llm_capable: bool = True) -> AgentStep:
        agent = info(key)
        live = self.bb.live and llm_capable
        step: AgentStep = {
            "index": len(self.steps), "agent": key, "agent_name": agent["name"], "role": agent["role"],  # type: ignore[typeddict-item]
            "status": "running", "input_summary": truncate(input_summary, 600), "output_summary": "", "output": None,
            "citations": [], "tools_used": [], "mode": "live" if live else "offline",
            "model": self.model if live else None, "started_at": now_iso(), "completed_at": None,
            "duration_ms": None, "tokens": None, "error": None,
        }
        self.steps.append(step)
        self._emit("step_started", step)
        if self.delay:
            time.sleep(self.delay)
        return step

    def _end(self, step: AgentStep, outcome: Outcome, summary: str, output: dict[str, Any],
             citations: list[Any] | None = None) -> None:
        book = self.bb.book
        summary = book.resolve(summary)
        output = book.resolve(json_safe(output))
        step["status"] = outcome.status  # type: ignore[typeddict-item]
        step["output_summary"] = truncate_markdown(summary, 1200)
        step["output"] = output
        step["citations"] = citations if citations is not None else book.cited(summary, output)
        step["tools_used"] = list(outcome.tools)
        step["mode"] = outcome.mode  # type: ignore[typeddict-item]
        step["model"] = outcome.model if outcome.mode == "live" else None
        step["completed_at"] = now_iso()
        step["duration_ms"] = int(outcome.duration_ms)
        step["tokens"] = ({"input_tokens": outcome.input_tokens, "output_tokens": outcome.output_tokens}
                          if outcome.mode == "live" else None)
        step["error"] = outcome.error
        self.bb.usage["llm_calls"] += outcome.llm_calls
        self.bb.usage["input_tokens"] += outcome.input_tokens
        self.bb.usage["output_tokens"] += outcome.output_tokens
        self._emit("step_failed" if outcome.status == "failed" else "step_completed", step)

    def _execute(self, offline_fn: Callable[[Blackboard], Outcome],
                 live_fn: Callable[[Blackboard], Outcome] | None = None) -> Outcome:
        """Run one agent: live when possible, offline twin on any live failure, safe default if
        even that fails. Never raises."""
        started = time.perf_counter()
        try:
            if self.bb.live and live_fn is not None:
                try:
                    outcome = live_fn(self.bb)
                except Exception as exc:
                    outcome = offline_fn(self.bb)
                    outcome.mode = "offline"
                    outcome.error = f"Live step failed, offline engine used: {truncate(str(exc), 240)}"
            else:
                outcome = offline_fn(self.bb)
        except Exception as exc:
            log.exception("Agent failed")
            outcome = Outcome(status="failed", error=f"{type(exc).__name__}: {truncate(str(exc), 240)}")
        outcome.duration_ms = int((time.perf_counter() - started) * 1000)
        return outcome

    # ---- run ---------------------------------------------------------------------------------
    def run(self) -> CarePipelineResult:
        bb = self.bb
        context = bb.context
        started_at, t0 = now_iso(), time.perf_counter()
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="care-agent") as pool:
            self._plan_of_work()

            # Stage A: risk analysis and evidence retrieval are independent.
            risk_future = pool.submit(self._execute, _risk_offline, _risk_live)
            evidence_future = pool.submit(self._execute, _evidence_offline, _evidence_live)
            self._risk_step(risk_future)
            self._evidence_step(evidence_future)

            # Stage B: the planner needs both.
            self._planner_step()

            # Stage C: three independent consumers of the plan.
            meds_future = pool.submit(self._execute, _meds_offline, _meds_live)
            writer_future = pool.submit(self._execute, _writer)
            followup_future = pool.submit(self._execute, _followup)
            self._meds_step(meds_future)
            self._writer_step(writer_future)
            self._followup_step(followup_future)

        # Stage D: critic, optional single revision.
        findings = self._critic_step(first_pass=True)
        revised = False
        if critic_checks.fixable_by_planner(findings):
            self._revision_step(findings)
            revised = True
            self._critic_step(first_pass=False)
        assert bb.critic is not None and bb.summary is not None and bb.medication_review is not None
        bb.critic["revised"] = revised

        capable_modes = [step["mode"] for step in self.steps[1:8] if step["agent"] in LLM_CAPABLE]
        mode = "live" if bb.live and capable_modes and all(m == "live" for m in capable_modes) else "offline"
        self._final_step(mode)

        return json_safe({
            "mode": mode, "model": self.model if mode == "live" else None,
            "started_at": started_at, "completed_at": now_iso(),
            "duration_ms": int((time.perf_counter() - t0) * 1000), "steps": self.steps,
            "risk_narrative": bb.risk_narrative,
            "plan": {"summary": bb.plan_header["summary"], "rationale": bb.plan_header["rationale"],
                     "goals": bb.plan_header["goals"], "interventions": bb.interventions},
            "medication_review": bb.medication_review, "discharge_summary": bb.summary,
            "followup_schedule": bb.schedule, "reminders": bb.reminder_drafts, "critic": bb.critic,
            "citations": bb.book.all(), "usage": bb.usage,
        })

    # ---- steps ---------------------------------------------------------------------------------
    def _plan_of_work(self) -> None:
        bb, context = self.bb, self.bb.context
        step = self._begin("orchestrator", f"Patient context for encounter {context['encounter'].get('id')}: "
                           f"{cx.describe_patient(context)}.", llm_capable=False)
        started = time.perf_counter()
        notes = []
        if not context.get("medications"):
            notes.append("No diabetes medicines recorded: medication safety will focus on the medicine count.")
        if bb.language != "en":
            notes.append(f"Patient documents and reminders will be written in {language_name(bb.language)}.")
        if cx.tier_rank(context) >= 2:
            notes.append("High-risk tier: the plan must include contact within 48 hours and will require clinician review.")
        if context.get("existing_plan"):
            notes.append(f"An existing plan (status {context['existing_plan'].get('status')}) will be superseded by this draft "
                         "only after clinician review.")
        work = [
            {"stage": 1, "agents": ["risk_analyst", "evidence_retriever"], "parallel": True},
            {"stage": 2, "agents": ["intervention_planner"], "parallel": False},
            {"stage": 3, "agents": ["medication_safety", "discharge_writer", "followup_coordinator"], "parallel": True},
            {"stage": 4, "agents": ["safety_critic"], "parallel": False, "may_request_revision": True},
        ]
        engine = f"Live LLM ({self.model})" if bb.live else "Offline engine (rules and templates)"
        summary = (f"Plan of work for **{context['patient'].get('name')}** ({cx.tier(context)} risk): Risk Analyst and "
                   f"Evidence Retriever in parallel, then the Intervention Planner, then Medication Safety, Discharge "
                   f"Writer and Follow-up Coordinator in parallel, then the Safety Critic with one revision if needed. "
                   f"Engine: {engine}.")
        if notes:
            summary += "\n" + "\n".join(f"- {note}" for note in notes)
        outcome = Outcome(tools=[_tool("patient_context", f"encounter {context['encounter'].get('id')}",
                                       f"{len(cx.drivers(context))} drivers, {len(context.get('diagnoses') or [])} diagnoses, "
                                       f"{len(context.get('medications') or [])} medicines")],
                          duration_ms=int((time.perf_counter() - started) * 1000))
        self._end(step, outcome, summary, {"plan_of_work": work, "language": bb.language, "notes": notes,
                                           "engine": "live" if bb.live else "offline"})

    def _risk_step(self, future: "Future[Outcome]") -> None:
        bb, risk = self.bb, self.bb.context["risk"]
        step = self._begin("risk_analyst", f"Risk {float(risk.get('probability') or 0) * 100:.0f}% ({cx.tier(bb.context)}, "
                           f"{float(risk.get('percentile') or 0):.1f}th percentile) with {len(cx.drivers(bb.context))} drivers.")
        outcome = future.result()
        payload = outcome.payload or {"analysis": narrative.analyse(bb.context),
                                      "narrative": f"{cx.tier(bb.context).capitalize()} readmission risk. Narrative unavailable."}
        bb.analysis, bb.risk_narrative = payload["analysis"], payload["narrative"]
        self._end(step, outcome, bb.risk_narrative, bb.analysis)

    def _evidence_step(self, future: "Future[Outcome]") -> None:
        bb = self.bb
        drivers = join_list([d["label"].lower() for d in cx.increasing_drivers(bb.context)[:3]]) or "the risk profile"
        dx = join_list([str(d["description"]).lower() for d in (bb.context.get("diagnoses") or [])[:2]]) or "no coded diagnosis"
        step = self._begin("evidence_retriever", f"Queries built from drivers ({drivers}), diagnoses ({dx}) and screening flags.")
        outcome = future.result()
        payload = outcome.payload or {"queries": [], "hits": [], "reranked": False}
        bb.queries, bb.hits = payload["queries"], payload["hits"]
        ids = [bb.book.id_for(hit) for hit in bb.hits]             # numbering happens here, in order
        documents = list(dict.fromkeys(hit.doc_title for hit in bb.hits))
        summary = (f"Retrieved {plural(len(bb.hits), 'passage')} from {plural(len(documents), 'document')} with "
                   f"{plural(len(bb.queries), 'query', 'queries')}"
                   + (" (re-ranked by the LLM)" if payload.get("reranked") else "") + ".")
        if bb.hits:
            summary += " Strongest: " + "; ".join(f"{hit.doc_title}: {hit.section.split(' > ')[-1]} [{cid}]"
                                                  for cid, hit in list(zip(ids, bb.hits))[:4]) + "."
        else:
            summary += " No passage cleared the retrieval floor."
        self._end(step, outcome, summary, {
            "queries": bb.queries, "passages": len(bb.hits), "documents": len(documents),
            "reranked": bool(payload.get("reranked")),
            "top": [{"id": cid, "doc_id": hit.doc_id, "section": hit.section, "score": hit.score}
                    for cid, hit in zip(ids, bb.hits)]},
            citations=[c for c in (bb.book.citation(cid) for cid in ids) if c])

    def _commit_plan(self, payload: dict[str, Any] | None) -> None:
        bb = self.bb
        if payload and payload.get("final"):
            bb.interventions = payload["final"]
        else:
            drafts = (payload or {}).get("drafts")
            if drafts is None:
                drafts = rules.draft_interventions(bb.context, bb.book)
            bb.interventions = rules.finalize(drafts, bb.book)
        header = rules.summarize(bb.context, bb.interventions)
        llm_header = (payload or {}).get("header") or {}
        bb.plan_header = {"summary": llm_header.get("summary") or header["summary"],
                          "rationale": llm_header.get("rationale") or header["rationale"],
                          "goals": llm_header.get("goals") or header["goals"]}
        if "clinician review" not in bb.plan_header["summary"].lower():
            bb.plan_header["summary"] = bb.plan_header["summary"].rstrip() + " Draft for clinician review."

    def _plan_summary_text(self, lead: str) -> str:
        counts = {p: sum(1 for i in self.bb.interventions if i["priority"] == p) for p in PRIORITIES}
        lines = [f"{lead} {plural(len(self.bb.interventions), 'intervention')} "
                 f"({counts['urgent']} urgent, {counts['high']} high, {counts['routine']} routine)."]
        for item in self.bb.interventions:
            cites = " ".join(f"[{c['id']}]" for c in item["citations"][:2])
            lines.append(f"- **{item['title']}** ({item['priority']}, {str(item['owner_role']).replace('_', ' ')}) {cites}".rstrip())
        return "\n".join(lines)

    def _plan_output(self) -> dict[str, Any]:
        return {"interventions": [{"type": i["type"], "title": i["title"], "priority": i["priority"],
                                   "owner_role": i["owner_role"], "due_in_days": i["due_in_days"],
                                   "linked_drivers": i["linked_drivers"]} for i in self.bb.interventions],
                "goals": self.bb.plan_header.get("goals", [])}

    def _planner_step(self) -> None:
        bb = self.bb
        step = self._begin("intervention_planner",
                           f"{cx.tier(bb.context).capitalize()} tier, top drivers "
                           f"{join_list([d['feature'] for d in cx.increasing_drivers(bb.context)[:3]]) or 'none'}, "
                           f"{plural(len(bb.hits), 'evidence passage')}, {len(INTERVENTION_CATALOG)} catalog interventions.")
        outcome = self._execute(_planner_offline, _planner_live)
        self._commit_plan(outcome.payload)
        self._end(step, outcome, self._plan_summary_text("Drafted"), self._plan_output())

    def _meds_step(self, future: "Future[Outcome]") -> None:
        bb = self.bb
        regimen = join_list([f"{m['name']} ({m['status']})" for m in bb.context.get("medications") or []]) or "no diabetes medicines"
        step = self._begin("medication_safety", f"Regimen: {regimen}; {bb.context['features'].get('num_medications')} "
                           f"medications during the stay; age {cx.age(bb.context)}.")
        outcome = future.result()
        review = outcome.payload if outcome.payload else {
            "summary": "Medication review unavailable; complete standard reconciliation.", "findings": [],
            "reconciliation_required": True}
        bb.medication_review = meds.finalize(review, bb.book)
        lines = [bb.medication_review["summary"]]
        for finding in bb.medication_review["findings"][:5]:
            lines.append(f"- **{finding['severity'].capitalize()}** ({finding['medication']}): {finding['issue']} "
                         f"{finding['recommendation']}")
        counts = {level: sum(1 for f in bb.medication_review["findings"] if f["severity"] == level)
                  for level in ("warning", "caution", "info")}
        self._end(step, outcome, "\n".join(lines), {
            "reconciliation_required": bb.medication_review["reconciliation_required"], "findings": counts,
            "medications_flagged": [f["medication"] for f in bb.medication_review["findings"]]})

    def _writer_step(self, future: "Future[Outcome]") -> None:
        bb = self.bb
        step = self._begin("discharge_writer", f"Going-home plan in {language_name(bb.language)} at a sixth-grade reading "
                           f"level for {plural(len(bb.context.get('diagnoses') or []), 'diagnosis', 'diagnoses')} and "
                           f"{plural(len(bb.context.get('medications') or []), 'medicine')}; "
                           f"{plural(len(bb.interventions), 'planned intervention')}.")
        outcome = future.result()
        draft = outcome.payload
        if not draft:
            draft = discharge.draft_offline(bb.context, bb.language, "simple", bb.book, [dict(i) for i in bb.interventions])
        bb.summary = discharge.finalize(draft, bb.book)
        stats = bb.summary.get("readability") or {}  # type: ignore[typeddict-item]
        method = {"none": "written directly", "llm": "translated by the LLM",
                  "template_phrasebook": "composed from the pre-translated phrasebook"}[bb.summary["translation_method"]]
        level = (f"Flesch-Kincaid grade {stats.get('grade_level')}" if stats.get("grade_level") is not None
                 else f"{stats.get('avg_sentence_words')} words per sentence")
        cites = " ".join(f"[{c['id']}]" for c in bb.summary["citations"])
        summary = (f"Wrote \"{bb.summary['title']}\" in {bb.summary['language_name']} ({method}): 7 sections, "
                   f"{plural(len(bb.summary['medications']), 'medicine')}, "
                   f"{plural(len(bb.summary['warning_signs']), 'warning sign')}. Readability: {level}. "
                   f"Guidance used: {cites or 'none above the retrieval floor'}.")
        self._end(step, outcome, summary, {
            "language": bb.summary["language"], "translation_method": bb.summary["translation_method"],
            "sections": [s["key"] for s in bb.summary["sections"]], "medications": len(bb.summary["medications"]),
            "warning_signs": len(bb.summary["warning_signs"]), "readability": stats})

    def _followup_step(self, future: "Future[Outcome]") -> None:
        bb = self.bb
        step = self._begin("followup_coordinator", f"{plural(len(bb.interventions), 'intervention')} to schedule across the "
                           f"30-day window; reminders in {language_name(bb.language)}.")
        outcome = future.result()
        payload = outcome.payload or {"schedule": build_schedule(bb.interventions), "reminders": []}
        bb.schedule, bb.reminder_drafts = payload["schedule"], payload["reminders"]
        before = sum(1 for s in bb.schedule if s["due_in_days"] == 0)
        when = "before discharge" if cx.is_inpatient(bb.context) else "due now (the patient is already home)"
        summary = (f"Scheduled {plural(len(bb.schedule), 'follow-up task')}: {before} {when}, "
                   f"{len(bb.schedule) - before} in the days after discharge. ")
        first = next((s for s in bb.schedule if s["due_in_days"] > 0), None)
        if first:
            summary += f"First contact after discharge: {first['title']} on day {first['due_in_days']}. "
        summary += f"Drafted {plural(len(bb.reminder_drafts), 'reminder')}"
        if bb.reminder_drafts:
            summary += " (" + join_list([f"{d['channel']}: {d['purpose'].replace('_', ' ')}" for d in bb.reminder_drafts]) + ")"
        summary += ". Reminders stay drafts until a staff member sends them."
        self._end(step, outcome, summary, {
            "schedule": bb.schedule,
            "reminders": [{"channel": d["channel"], "purpose": d["purpose"], "language": d["language"],
                           "send_offset_days": d["send_offset_days"], "characters": len(d["body"])}
                          for d in bb.reminder_drafts]})

    def _run_hard_checks(self) -> list[dict[str, Any]]:
        bb = self.bb
        assert bb.summary is not None and bb.medication_review is not None
        return critic_checks.hard_checks(
            bb.context, interventions=bb.interventions, medication_review=bb.medication_review, summary=bb.summary,
            reminder_drafts=bb.reminder_drafts, language=bb.language,
            fixed_drivers_noted=list(bb.analysis.get("fixed_drivers") or []), acknowledged=bb.acknowledged)

    def _critic_step(self, *, first_pass: bool) -> list[dict[str, Any]]:
        bb = self.bb
        step = self._begin("safety_critic",
                           ("Draft package: " if first_pass else "Revised package: ")
                           + f"{plural(len(bb.interventions), 'intervention')}, medication review, discharge summary "
                           f"({bb.language}) and {plural(len(bb.reminder_drafts), 'reminder')}.",
                           llm_capable=first_pass)
        started = time.perf_counter()
        outcome = Outcome(tools=[_tool("checklist", f"{len(critic_checks.HARD_CHECKS)} deterministic checks", "")])
        extra_checks: list[str] = []
        try:
            findings = self._run_hard_checks()
        except Exception as exc:
            log.exception("Critic checks failed")
            findings = [{"severity": "warning", "category": "safety", "check": "critic_error",
                         "message": f"The automatic safety checks could not be completed ({type(exc).__name__}).",
                         "recommendation": "Review the whole draft manually before approval."}]
            outcome.status, outcome.error = "failed", f"{type(exc).__name__}: {exc}"
        if first_pass and bb.live and outcome.status != "failed":
            try:
                llm_findings, result = _critic_llm(bb, findings)
                findings += llm_findings
                extra_checks.append("llm_qualitative_review")
                outcome.mode = "live"
                outcome.add_usage(result)
                outcome.tools.append(_tool("llm_review", "qualitative review of the package",
                                           f"{len(llm_findings)} additional finding(s)"))
            except Exception as exc:
                outcome.error = f"Live qualitative review failed, deterministic checks only: {truncate(str(exc), 200)}"
        bb.critic_findings = findings
        bb.critic = critic_checks.build_report(findings, revised=not first_pass, extra_checks=extra_checks)
        outcome.tools[0]["result_summary"] = f"{len(findings)} finding(s), verdict {bb.critic['verdict']}"
        outcome.duration_ms = int((time.perf_counter() - started) * 1000)
        lines = [f"**Verdict: {bb.critic['verdict'].replace('_', ' ')}.** {bb.critic['summary']}"]
        for finding in bb.critic["findings"][:6]:
            lines.append(f"- **{finding['severity'].capitalize()}** ({finding['category']}): {finding['message']}")
        if first_pass and critic_checks.fixable_by_planner(findings):
            lines.append("Sending the plan back to the Intervention Planner for one revision.")
        self._end(step, outcome, "\n".join(lines), {
            "verdict": bb.critic["verdict"], "checks_run": bb.critic["checks_run"],
            "blockers": sum(1 for f in findings if f["severity"] == "blocker"),
            "warnings": sum(1 for f in findings if f["severity"] == "warning"),
            "revision_requested": bool(first_pass and critic_checks.fixable_by_planner(findings))})
        return findings

    def _revision_step(self, findings: list[dict[str, Any]]) -> None:
        """Planner revision: a deterministic repair of the gaps the critic found (both modes)."""
        bb, context, book = self.bb, self.bb.context, self.bb.book
        blockers = [f["message"] for f in findings if f["severity"] == "blocker"]
        step = self._begin("intervention_planner", "Revision requested by the Safety Critic: " + " ".join(blockers[:3]),
                           llm_capable=False)
        started = time.perf_counter()
        outcome = Outcome(tools=[_tool("catalog_lookup", "driver-to-intervention map", ""),
                                 _tool("kb_search", "evidence for the added interventions", "")])
        changes: list[str] = []
        try:
            existing = {item["type"] for item in bb.interventions}
            drafts: list[RecommendedIntervention] = []
            for drv in critic_checks.unaddressed_drivers(context, bb.interventions):
                addition = rules.addition_for_driver(drv["feature"], context, existing, book)
                if addition is not None:
                    drafts.append(addition)
                    existing.add(addition["type"])
                    changes.append(f"Added **{addition['title']}** to address {drv['label'].lower()} ({drv['value']}).")
                else:
                    bb.acknowledged.add(drv["feature"])
                    changes.append(f"No catalog intervention applies to {drv['label'].lower()}; flagged for clinician judgement.")
            if cx.tier_rank(context) >= 2 and not critic_checks.has_early_contact(bb.interventions) \
                    and "followup_call_48h" not in existing:
                addition = rules.early_contact(context, book)
                drafts.append(addition)
                changes.append(f"Added **{addition['title']}** so the patient is contacted within 48 hours.")
            for item in bb.interventions:
                if not item.get("citations"):
                    catalog_item = CATALOG_BY_TYPE.get(item["type"])
                    query = (" ".join(catalog_item["kb_tags"]) + " " + catalog_item["label"]) if catalog_item else item["title"]
                    hits = [h for h in get_kb().search(query, k=1) if h.score >= RETRIEVAL_FLOOR]
                    if hits:
                        item["rationale"] = f"{item['rationale'].rstrip('.')} [{book.id_for(hits[0])}]."
                        item["citations"] = book.cited(item["rationale"])
                        changes.append(f"Attached guideline evidence to **{item['title']}**.")
            bb.interventions = rules.sort_interventions(bb.interventions + rules.finalize(drafts, book))
            rules.link_drivers(bb.interventions, context)
            header = rules.summarize(context, bb.interventions)
            bb.plan_header = {"summary": header["summary"], "rationale": header["rationale"], "goals": header["goals"]}
            if bb.acknowledged:
                labels = [d["label"].lower() for d in cx.increasing_drivers(context) if d["feature"] in bb.acknowledged]
                bb.plan_header["rationale"] += (f"\n- No catalog intervention fits {join_list(labels)}: "
                                                "left to clinician judgement at review.")
            # keep the dependent artefacts consistent with the revised plan
            bb.schedule = build_schedule(bb.interventions)
            if bb.summary is not None:
                types = {item["type"] for item in bb.interventions}
                for section in bb.summary["sections"]:
                    if section["key"] == "appointments":
                        section["items"] = discharge.appointment_items(context, bb.language, types)
                bb.summary["plain_text"] = discharge.rebuild_plain_text(bb.summary)
            have = {(d["channel"], d["purpose"]) for d in bb.reminder_drafts}
            for channel, purpose, offset, task_type in reminders.plan_reminders(context, [dict(i) for i in bb.interventions]):
                if (channel, purpose) not in have:
                    draft = reminders.build_offline(context, channel, purpose, bb.language)
                    draft["send_offset_days"] = offset
                    draft["related_task_type"] = None if task_type == "custom" else task_type
                    bb.reminder_drafts.append(draft)
                    changes.append(f"Drafted an extra {channel} reminder ({purpose.replace('_', ' ')}).")
        except Exception as exc:
            log.exception("Plan revision failed")
            outcome.status, outcome.error = "failed", f"{type(exc).__name__}: {truncate(str(exc), 240)}"
        outcome.duration_ms = int((time.perf_counter() - started) * 1000)
        outcome.tools[0]["result_summary"] = f"{len(changes)} change(s)"
        outcome.tools[1]["result_summary"] = "citations attached"
        lead = "Revised the plan after the safety review:" if changes else "The safety review asked for a revision; no automatic change was possible."
        summary = lead + ("\n" + "\n".join(f"- {change}" for change in changes) if changes else "")
        summary += "\n" + self._plan_summary_text("The plan now has")
        output = self._plan_output()
        output["changes"] = changes
        self._end(step, outcome, summary, output)

    def _final_step(self, mode: str) -> None:
        bb = self.bb
        assert bb.critic is not None and bb.summary is not None
        step = self._begin("orchestrator", "Outputs of all agents on the shared blackboard.", llm_capable=False)
        started = time.perf_counter()
        fallbacks = [s["agent_name"] for s in self.steps if s.get("error")]
        review = "Clinician review is mandatory for this tier." if cx.tier_rank(bb.context) >= 2 else \
            "A coordinator or clinician may approve this plan."
        summary = (f"Assembled the draft package: {plural(len(bb.interventions), 'intervention')}, a medication review with "
                   f"{plural(len((bb.medication_review or {}).get('findings') or []), 'finding')}, the going-home plan in "
                   f"{bb.summary['language_name']}, {plural(len(bb.schedule), 'scheduled task')} and "
                   f"{plural(len(bb.reminder_drafts), 'reminder draft')}, backed by "
                   f"{plural(len(bb.book.all()), 'guideline citation')}. Critic verdict: "
                   f"**{bb.critic['verdict'].replace('_', ' ')}**"
                   + (" after one revision" if bb.critic["revised"] else "") + f". {review} Nothing is active until it is reviewed.")
        if fallbacks:
            summary += f"\nSteps that recorded an error or fell back to the offline engine: {join_list(list(dict.fromkeys(fallbacks)))}."
        outcome = Outcome(tools=[_tool("patient_context", "blackboard", "result assembled")],
                          duration_ms=int((time.perf_counter() - started) * 1000))
        self._end(step, outcome, summary, {
            "mode": mode, "interventions": len(bb.interventions), "citations": len(bb.book.all()),
            "critic_verdict": bb.critic["verdict"], "revised": bb.critic["revised"],
            "steps": len(self.steps), "usage": dict(bb.usage), "requires_clinician_review": cx.tier_rank(bb.context) >= 2})


def truncate_markdown(text: str, limit: int) -> str:
    """Cut at a line boundary so markdown lists are not broken mid-item."""
    if len(text) <= limit:
        return text
    kept: list[str] = []
    size = 0
    for line in text.split("\n"):
        if size + len(line) + 1 > limit - 2:
            break
        kept.append(line)
        size += len(line) + 1
    return ("\n".join(kept) if kept else text[: limit - 1]).rstrip() + "\n…"


def run_pipeline(context: PatientContext, *, language: str, llm: LlmClient, on_step: StepCallback | None = None,
                 force_offline: bool = False, step_delay_ms: int = 0) -> CarePipelineResult:
    return Pipeline(context, language=language, llm=llm, on_step=on_step, force_offline=force_offline,
                    step_delay_ms=step_delay_ms).run()
