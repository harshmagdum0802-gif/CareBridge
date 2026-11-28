"""Deterministic medication-safety rules over the recorded diabetes regimen.

The dataset records only diabetes medicines (23 drug columns) and the total number of
medicines administered, so the rules cover exactly that: insulin changes, sulfonylureas in
older adults, metformin with kidney disease, glitazones with heart failure, polypharmacy and
regimen changes. Findings are flags for the pharmacist and prescriber, never dose advice.
"""
from __future__ import annotations

from app.ai import clinical as cx
from app.ai.rag import RETRIEVAL_FLOOR, CitationBook, get_kb
from app.ai.util import join_list, plural
from app.contracts import MedicationFinding, MedicationReview, PatientContext

SEVERITY_RANK = {"warning": 0, "caution": 1, "info": 2}


def _cite(book: CitationBook, query: str) -> str:
    hits = [hit for hit in get_kb().search(query, k=2) if hit.score >= RETRIEVAL_FLOOR]
    return f" {book.marker(hits[0])}" if hits else ""


def draft_review(context: PatientContext, book: CitationBook) -> MedicationReview:
    """Unresolved review (text contains citation markers)."""
    f = context["features"]
    age = cx.age(context)
    n_meds = int(f.get("num_medications") or 0)
    names = cx.med_names(context)
    insulin = cx.medication_status(context, "insulin")
    sulfonylureas = cx.on_sulfonylurea(context)
    kidney = cx.has_condition(context, "kidney")
    heart_failure = cx.has_condition(context, "heart_failure")
    changed = cx.changed_meds(context)
    findings: list[MedicationFinding] = []

    def add(severity: str, medication: str, issue: str, recommendation: str, query: str) -> None:
        findings.append({"severity": severity, "medication": medication,  # type: ignore[typeddict-item]
                         "issue": issue, "recommendation": recommendation + _cite(book, query),
                         "citations": []})

    if insulin in ("Up", "Down"):
        direction = "increased" if insulin == "Up" else "decreased"
        extra = [text for cond, text in ((age >= 75, f"age {age}"), (kidney, "kidney disease"),
                                         (cx.flag(context, "lives_alone"), "lives alone")) if cond]
        severity = "warning" if (insulin == "Up" and extra) else "caution"
        issue = f"Insulin dose {direction} during the stay"
        if extra:
            issue += f" in a patient with added low blood sugar risk ({join_list(extra)})"
        add(severity, "insulin", issue + ".",
            "Prescriber to confirm the discharge insulin regimen; nurse teach-back on injection, monitoring and "
            "low blood sugar before discharge; ask about readings on the 48-hour call.",
            "insulin dose change discharge risk of hypoglycemia who is at highest risk teach-back")
    elif insulin == "Steady" and age >= 75:
        add("info", "insulin", f"Insulin continued unchanged in a {age}-year-old.",
            "Confirm the patient or caregiver can still manage injections and recognise low blood sugar.",
            "insulin older adults highest risk of hypoglycemia after discharge")

    if sulfonylureas and age >= 65:
        severity = "warning" if (age >= 75 or insulin) and (kidney or insulin or age >= 75) else "caution"
        with_insulin = " together with insulin" if insulin else ""
        add(severity, join_list(sulfonylureas),
            f"{join_list(sulfonylureas).capitalize()} is a sulfonylurea{with_insulin} in a {age}-year-old: "
            "risk of prolonged low blood sugar.",
            "Highlight for prescriber review and teach low blood sugar recognition and treatment.",
            "sulfonylureas in older adults prolonged low blood sugar pharmacist highlights prescriber review")
    elif sulfonylureas and insulin:
        add("caution", join_list(sulfonylureas),
            f"{join_list(sulfonylureas).capitalize()} (sulfonylurea) is combined with insulin.",
            "Teach low blood sugar recognition and confirm the combination with the prescriber.",
            "insulin together with a sulfonylurea risk of low blood sugar")

    metformin = [name for name in names if name in cx.METFORMIN_CONTAINING]
    if metformin and kidney:
        add("warning", join_list(metformin),
            f"{join_list(metformin).capitalize()} is prescribed and a kidney diagnosis is recorded.",
            "Pharmacist to check the latest kidney function and ask the prescriber to confirm that metformin "
            "remains appropriate before discharge.",
            "metformin review when kidney function is reduced eGFR renal dosing")

    glitazones = [name for name in names if name in cx.THIAZOLIDINEDIONES]
    if glitazones and heart_failure:
        add("warning", join_list(glitazones),
            f"{join_list(glitazones).capitalize()} (glitazone) is prescribed and heart failure is recorded: "
            "glitazones can cause fluid retention.",
            "Flag for prescriber review before discharge.",
            "glitazone pioglitazone rosiglitazone fluid retention heart failure prescriber review")

    if n_meds >= 15:
        severity = "warning" if n_meds >= 20 and age >= 75 else "caution"
        add(severity, "regimen", f"Polypharmacy: {n_meds} medications administered during the stay"
            + (f" in a {age}-year-old." if age >= 65 else "."),
            "Pharmacist-led reconciliation and a structured medication review with the prescriber; one written "
            "list with new, changed and stopped medicines marked.",
            "polypharmacy structured medication review older adults mandatory pharmacist reconciliation")

    other_changed = [m for m in changed if m["name"] != "insulin"]
    if other_changed:
        described = join_list([f"{m['name']} ({m['change_text']})" for m in other_changed])
        add("caution" if len(other_changed) > 1 else "info", join_list([m["name"] for m in other_changed]),
            f"Dose changed during the stay: {described}.",
            "Mark the change and its reason on the discharge list and add a medication review call around day 5.",
            "regimen change follow-up medication adherence review call day 5")
    elif bool(f.get("med_change")) and not changed:
        add("info", "regimen", "A diabetes medication change is recorded for this stay without a dose direction.",
            "Confirm with the prescriber what was started or stopped and explain it to the patient.",
            "explaining medication changes to the patient what changed and why")

    if cx.flag(context, "poor_glycemic_control") and not names:
        add("caution", "regimen", "Poor glycemic control is recorded but no diabetes medicine is listed at discharge.",
            "Confirm the intended diabetes treatment plan with the prescriber before discharge.",
            "actions for poor glycemic control prescriber reviews the diabetes regimen before discharge")

    findings.sort(key=lambda item: SEVERITY_RANK[item["severity"]])
    reconciliation_required = bool(
        n_meds >= 10 or changed or f.get("med_change") or cx.tier_rank(context) >= 2
        or (kidney and names) or insulin in ("Up", "Down"))

    if not findings:
        add("info", "regimen", "No specific safety flags from the recorded diabetes regimen.",
            "Complete standard reconciliation and confirm the patient can explain each medicine.",
            "medication reconciliation steps explaining changes to the patient")

    counts = {level: sum(1 for item in findings if item["severity"] == level) for level in SEVERITY_RANK}
    regimen = join_list([f"{m['name']} ({m['change_text']})" for m in context.get("medications") or []]) \
        or "no diabetes medicines recorded"
    summary = (f"{plural(len(names), 'diabetes medicine')} recorded: {regimen}. {n_meds} medications in total "
               f"during the stay. {counts['warning']} warning, {counts['caution']} caution and "
               f"{counts['info']} information finding(s). ")
    summary += ("Pharmacist reconciliation is required before discharge." if reconciliation_required
                else "Standard reconciliation by the discharging team is sufficient.")
    summary += " Findings are flags for the pharmacist and prescriber; no dose advice is given."
    return {"summary": summary, "findings": findings, "reconciliation_required": reconciliation_required}


def finalize(review: MedicationReview, book: CitationBook) -> MedicationReview:
    resolved: MedicationReview = book.resolve(dict(review))
    for finding in resolved["findings"]:
        finding["citations"] = book.cited(finding["recommendation"], finding["issue"])
    return resolved


def review(context: PatientContext, book: CitationBook | None = None) -> MedicationReview:
    book = book or CitationBook()
    return finalize(draft_review(context, book), book)
