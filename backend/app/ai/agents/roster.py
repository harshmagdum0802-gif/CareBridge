"""The eight agents of the care pipeline (keys fixed by contracts.AGENT_ORDER)."""
from __future__ import annotations

from app.contracts import AGENT_ORDER, AgentInfo

_AGENTS: dict[str, tuple[str, str, str, list[str]]] = {
    "orchestrator": (
        "Orchestrator", "Reads the patient context, plans the work and assembles the result",
        "Supervisor of the care team. Decides which agents run and in which order, runs independent agents "
        "concurrently, keeps the shared blackboard, triggers one revision when the critic asks for it and "
        "assembles the draft package for clinician review.",
        ["patient_context"]),
    "risk_analyst": (
        "Risk Analyst", "Explains the risk score and its drivers",
        "Turns the model's probability, percentile and signed drivers into a clinician-facing narrative and "
        "separates the drivers the team can act on from the fixed ones.",
        ["risk_drivers"]),
    "evidence_retriever": (
        "Evidence Retriever", "Finds the guideline passages that apply to this patient",
        "Builds search queries from the risk drivers, diagnoses, medicines and screening flags, runs hybrid "
        "BM25 + TF-IDF retrieval over the knowledge base and ranks the passages (LLM re-ranking when live).",
        ["kb_search"]),
    "intervention_planner": (
        "Intervention Planner", "Maps drivers and evidence to prioritised interventions",
        "Chooses catalog interventions for this patient, each with a rationale tied to specific driver values, "
        "a priority, an owner role, timing and guideline citations. Revises the plan once if the critic finds gaps.",
        ["catalog_lookup", "kb_search"]),
    "medication_safety": (
        "Medication Safety", "Checks the recorded regimen for discharge risks",
        "Reviews insulin changes, sulfonylureas in older adults, metformin with kidney disease, glitazones with "
        "heart failure, polypharmacy and regimen changes. Produces flags for the pharmacist and prescriber, "
        "never dose advice.",
        ["med_rules", "kb_search"]),
    "discharge_writer": (
        "Discharge Writer", "Writes the plain-language going-home plan",
        "Writes the patient's discharge summary and instructions at a sixth-grade reading level in the requested "
        "language, with condition-specific warning signs, medicines, appointments and who to call.",
        ["kb_search", "phrasebook"]),
    "followup_coordinator": (
        "Follow-up Coordinator", "Builds the follow-up schedule and reminder drafts",
        "Expands the plan into a dated follow-up schedule by owner and channel and drafts privacy-safe reminder "
        "messages in the patient's language.",
        ["catalog_lookup", "reminder_templates"]),
    "safety_critic": (
        "Safety Critic", "Checks the whole draft before it reaches the clinician",
        "Runs deterministic safety checks (drivers addressed, citations present, no doses, medicine consistency, "
        "early contact, language, disclaimer, reading level, privacy) and can send the plan back for one revision.",
        ["checklist"]),
}


def roster() -> list[AgentInfo]:
    return [{"key": key, "name": _AGENTS[key][0], "role": _AGENTS[key][1],  # type: ignore[typeddict-item]
             "description": _AGENTS[key][2], "tools": list(_AGENTS[key][3]), "order": order}
            for order, key in enumerate(AGENT_ORDER)]


def info(key: str) -> AgentInfo:
    return next(agent for agent in roster() if agent["key"] == key)
