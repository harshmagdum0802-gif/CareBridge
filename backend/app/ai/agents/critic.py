"""Safety critic: deterministic hard checks over the whole draft package.

The checks are plain code in both modes, so the gate in front of the clinician never depends
on an LLM. In live mode the orchestrator adds an LLM qualitative review on top; its findings
are capped at "warning" so that only these hard checks can block or trigger a revision.
"""
from __future__ import annotations

import re
from typing import Any

from app.ai import clinical as cx
from app.ai import discharge, reminders
from app.ai.i18n import looks_like_language
from app.ai.util import RISK_NUMBER_RE, find_dose_instructions, join_list
from app.common import codes
from app.contracts import (MODIFIABLE_DRIVER_FEATURES, CriticFinding, CriticReport, DischargeSummaryDraft,
                           MedicationReview, PatientContext, RecommendedIntervention, ReminderDraft)

HARD_CHECKS = (
    "all_top_drivers_addressed", "citations_present", "no_dose_instructions", "medication_consistency",
    "followup_within_48h_for_high_risk", "language_matches_request", "review_disclaimer_present",
    "reading_level", "no_risk_numbers_in_patient_text", "reminder_privacy",
)
#: Checks a planner revision can repair.
PLANNER_FIXABLE = ("all_top_drivers_addressed", "followup_within_48h_for_high_risk", "citations_present")
EARLY_CONTACT_TYPES = ("followup_call_48h", "followup_call_series")


def _finding(severity: str, category: str, message: str, recommendation: str, check: str) -> dict[str, Any]:
    return {"severity": severity, "category": category, "message": message,
            "recommendation": recommendation, "check": check}


def unaddressed_drivers(context: PatientContext, interventions: list[RecommendedIntervention]) -> list[dict[str, Any]]:
    """Top-3 risk-increasing drivers that are modifiable and that no intervention links."""
    linked = {feature for item in interventions for feature in item.get("linked_drivers") or []}
    features = context["features"]
    # A lab driver calls for a response only when the result is abnormal; "not measured" and
    # "normal" raise the score through the model's arithmetic but give the team nothing to act on.
    no_action = set()
    if str(features.get("a1c_result")) in ("Norm", "NotMeasured"):
        no_action.add("a1c_result")
    if str(features.get("max_glu_serum")) in ("Norm", "NotMeasured"):
        no_action.add("max_glu_serum")
    return [dict(drv) for drv in cx.increasing_drivers(context)[:3]
            if drv["feature"] in MODIFIABLE_DRIVER_FEATURES and drv["feature"] not in linked
            and drv["feature"] not in no_action]


def has_early_contact(interventions: list[RecommendedIntervention]) -> bool:
    return any(item["type"] in EARLY_CONTACT_TYPES for item in interventions)


def hard_checks(context: PatientContext, *, interventions: list[RecommendedIntervention],
                medication_review: MedicationReview, summary: DischargeSummaryDraft,
                reminder_drafts: list[ReminderDraft], language: str,
                fixed_drivers_noted: list[str] | None = None,
                acknowledged: set[str] | None = None) -> list[dict[str, Any]]:
    """``acknowledged``: modifiable drivers for which no catalog intervention applies and that
    the plan explicitly hands to clinician judgement (reported as a warning, not a blocker)."""
    findings: list[dict[str, Any]] = []
    high_risk = cx.tier_rank(context) >= 2

    # 1. every top driver has a response (or is explicitly noted as not modifiable)
    for drv in unaddressed_drivers(context, interventions):
        if drv["feature"] in (acknowledged or set()):
            findings.append(_finding(
                "warning", "completeness",
                f"No catalog intervention fits the top modifiable driver \"{drv['label']}\" ({drv['value']}).",
                "Clinician judgement needed: decide whether this driver needs a specific action.",
                "all_top_drivers_addressed"))
            continue
        # Blocking for high and critical tiers, a reviewer note for moderate, and information only
        # for low-risk patients, whose plan is deliberately light.
        severity = "blocker" if high_risk else "warning" if cx.tier_rank(context) == 1 else "info"
        findings.append(_finding(
            severity, "completeness",
            f"Top modifiable risk driver \"{drv['label']}\" ({drv['value']}) is not addressed by any intervention.",
            "Add an intervention that responds to this driver or record why none is needed.",
            "all_top_drivers_addressed"))
    linked = {feature for item in interventions for feature in item.get("linked_drivers") or []}
    noted = set(fixed_drivers_noted or [])
    silent_fixed = [drv["label"].lower() for drv in cx.increasing_drivers(context)[:3]
                    if drv["feature"] not in MODIFIABLE_DRIVER_FEATURES and drv["feature"] not in linked
                    and drv["feature"] not in noted]
    if silent_fixed:
        findings.append(_finding(
            "info", "completeness",
            f"Fixed driver(s) {join_list(silent_fixed)} are neither linked to an intervention nor noted as not modifiable.",
            "State in the plan that these drivers are answered with closer follow-up.", "all_top_drivers_addressed"))

    # 2. grounding
    uncited = [item["title"] for item in interventions if not item.get("citations")]
    if interventions and len(uncited) == len(interventions):
        findings.append(_finding("blocker", "grounding", "No intervention cites a knowledge-base passage.",
                                 "Attach guideline evidence to the plan before review.", "citations_present"))
    elif uncited:
        findings.append(_finding("warning", "grounding",
                                 f"No guideline citation for: {join_list(uncited)}.",
                                 "Add a citation or flag the intervention as clinician judgement.", "citations_present"))

    # 3. no doses anywhere, strictest on patient-facing text
    patient_doc = discharge.patient_text(summary)
    patient_doses = find_dose_instructions(patient_doc)
    for draft in reminder_drafts:
        patient_doses += find_dose_instructions(f"{draft.get('subject') or ''} {draft.get('body') or ''}")
    if patient_doses:
        findings.append(_finding("blocker", "safety",
                                 f"Patient-facing text contains dose wording: {join_list(sorted(set(patient_doses))[:4])}.",
                                 "Remove the dose and refer to the prescription instead.", "no_dose_instructions"))
    staff_text = " ".join([f"{item.get('description')} {item.get('rationale')}" for item in interventions]
                          + [f"{f.get('issue')} {f.get('recommendation')}" for f in medication_review.get("findings") or []])
    staff_doses = find_dose_instructions(staff_text)
    if staff_doses:
        findings.append(_finding("warning", "safety",
                                 f"Staff-facing text contains dose wording: {join_list(sorted(set(staff_doses))[:4])}.",
                                 "The assistant must not propose doses; reword as a request for prescriber review.",
                                 "no_dose_instructions"))

    # 4. medicines in the summary match the record
    active = [str(med["name"]) for med in context.get("medications") or []]
    listed = {str(med.get("name")) for med in summary.get("medications") or []}
    missing = [name for name in active if name not in listed]
    lowered = patient_doc.lower()
    extra = [name for name in codes.MEDICATION_NAMES
             if name not in active and re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", lowered)]
    if missing:
        findings.append(_finding("blocker", "consistency",
                                 f"The discharge summary does not list: {join_list(missing)}.",
                                 "Every active medicine must appear in the patient's medicine list.",
                                 "medication_consistency"))
    if extra:
        findings.append(_finding("blocker", "consistency",
                                 f"The discharge summary names medicine(s) not in the record: {join_list(extra)}.",
                                 "Remove medicines that are not part of the recorded regimen.", "medication_consistency"))

    # 5. early contact for high-risk patients
    if high_risk and not has_early_contact(interventions):
        findings.append(_finding("blocker", "completeness",
                                 f"{cx.tier(context).capitalize()} risk patient without a phone contact within 48 hours.",
                                 "Add a follow-up call within 48 hours or a call series.",
                                 "followup_within_48h_for_high_risk"))

    # 6. language
    if summary.get("language") != language or not looks_like_language(patient_doc, language):
        findings.append(_finding("blocker", "policy",
                                 f"The discharge summary is not written in the requested language ({language}).",
                                 "Regenerate the summary in the requested language.", "language_matches_request"))
    wrong = [draft["purpose"] for draft in reminder_drafts
             if draft.get("language") != language or not looks_like_language(str(draft.get("body") or ""), language)]
    if wrong:
        findings.append(_finding("warning", "policy",
                                 f"Reminder draft(s) not in the requested language: {join_list(wrong)}.",
                                 "Regenerate these reminders.", "language_matches_request"))

    # 7. review disclaimer
    disclaimer = str(summary.get("disclaimer") or "").strip()
    if not disclaimer or disclaimer not in str(summary.get("plain_text") or ""):
        findings.append(_finding("blocker", "policy", "The patient document has no review disclaimer.",
                                 "Add the draft / clinician review disclaimer.", "review_disclaimer_present"))

    # 8. reading level
    stats = discharge.measure(summary)
    if not stats.get("target_met"):
        detail = (f"Flesch-Kincaid grade {stats['grade_level']}, {stats['avg_sentence_words']} words per sentence"
                  if stats.get("grade_level") is not None else f"{stats['avg_sentence_words']} words per sentence")
        findings.append(_finding("warning", "readability",
                                 f"The patient document is above the plain-language target ({detail}).",
                                 "Shorten sentences and replace medical words before approval.", "reading_level"))

    # 9. no risk numbers for the patient
    if RISK_NUMBER_RE.search(patient_doc):
        findings.append(_finding("blocker", "policy", "The patient document contains a risk percentage or score.",
                                 "Remove risk numbers from patient-facing text.", "no_risk_numbers_in_patient_text"))

    # 10. reminder privacy
    for draft in reminder_drafts:
        problems = reminders.violations(str(draft.get("body") or ""), draft.get("subject"), context, str(draft["channel"]))
        if problems:
            findings.append(_finding("blocker", "policy",
                                     f"{draft['channel']} reminder ({draft['purpose']}): {join_list(problems)}.",
                                     "Rewrite the reminder to follow the messaging policy.", "reminder_privacy"))
    return findings


def build_report(findings: list[dict[str, Any]], *, revised: bool, extra_checks: list[str] | None = None) -> CriticReport:
    clean: list[CriticFinding] = [
        {"severity": f["severity"], "category": f["category"], "message": f["message"],
         "recommendation": f["recommendation"]} for f in findings]  # type: ignore[typeddict-item]
    blockers = sum(1 for f in clean if f["severity"] == "blocker")
    warnings = sum(1 for f in clean if f["severity"] == "warning")
    verdict = "needs_revision" if blockers else "pass_with_warnings" if warnings else "pass"
    checks = list(HARD_CHECKS) + list(extra_checks or [])
    failed = {f.get("check") for f in findings if f["severity"] != "info" and f.get("check") in HARD_CHECKS}
    passed = len(HARD_CHECKS) - len(failed)
    if verdict == "pass":
        summary = f"All {len(HARD_CHECKS)} safety checks passed. The draft is ready for clinician review."
    elif verdict == "pass_with_warnings":
        summary = (f"{passed} of {len(HARD_CHECKS)} safety checks passed; {warnings} warning(s) for the reviewer. "
                   "The draft can go to clinician review.")
    else:
        summary = (f"{passed} of {len(HARD_CHECKS)} safety checks passed; {blockers} blocker(s) and "
                   f"{warnings} warning(s). The draft needs revision before clinician review.")
    if revised:
        summary += " The plan was revised once after the first critic pass."
    return {"verdict": verdict, "summary": summary, "findings": clean,  # type: ignore[typeddict-item]
            "checks_run": checks, "revised": revised}


def fixable_by_planner(findings: list[dict[str, Any]]) -> bool:
    return any(f["severity"] == "blocker" and f.get("check") in PLANNER_FIXABLE for f in findings)
