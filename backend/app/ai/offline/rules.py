"""Rule engine: risk tier, drivers, diagnoses, medications and context flags -> catalog
interventions, each with a patient-specific rationale and guideline evidence.

Text produced here carries citation *markers* (see ``app.ai.rag.citations``); callers resolve
them into ``[C#]`` ids with ``finalize``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.ai import clinical as cx
from app.ai.rag import RETRIEVAL_FLOOR, CitationBook, Hit, get_kb
from app.ai.util import join_list, plural
from app.common.catalog import CATALOG_BY_TYPE
from app.contracts import DRIVER_FEATURES, MODIFIABLE_DRIVER_FEATURES, PatientContext, RecommendedIntervention

PRIORITY_RANK = {"urgent": 0, "high": 1, "routine": 2}
TIER_CAP = {"low": 2, "moderate": 3, "high": 6, "critical": 7}

#: Which interventions respond to which driver, most specific first. Used to link drivers to
#: interventions and by the safety critic's revision step.
DRIVER_RESPONSES: dict[str, tuple[str, ...]] = {
    "num_medications": ("medication_reconciliation", "medication_review_call"),
    "med_change": ("medication_reconciliation", "medication_review_call"),
    "insulin": ("insulin_teaching", "medication_reconciliation", "medication_review_call"),
    "oral_diabetes_meds": ("medication_reconciliation", "medication_review_call"),
    "diabetes_med": ("medication_reconciliation", "diabetes_education"),
    "a1c_result": ("diabetes_education", "insulin_teaching", "specialist_referral"),
    "max_glu_serum": ("diabetes_education", "insulin_teaching", "specialist_referral"),
    "discharge_disposition": ("home_health_referral", "home_visit", "clinician_discharge_review"),
    "time_in_hospital": ("pcp_appointment_7d", "fall_risk_assessment", "home_health_referral",
                         "clinician_discharge_review"),
    "number_inpatient": ("followup_call_series", "home_visit", "clinician_discharge_review", "followup_call_48h"),
    "number_emergency": ("followup_call_series", "followup_call_48h", "pcp_appointment_7d"),
    "number_outpatient": ("pcp_appointment_7d", "followup_call_series", "followup_call_48h"),
    "primary_diagnosis": ("specialist_referral", "telemonitoring", "pcp_appointment_7d", "followup_call_series",
                          "followup_call_48h"),
    "secondary_diagnoses": ("specialist_referral", "pcp_appointment_7d", "followup_call_48h", "followup_call_series"),
    "number_diagnoses": ("pcp_appointment_7d", "discharge_teach_back", "followup_call_48h", "followup_call_series"),
    "num_lab_procedures": ("pcp_appointment_7d", "followup_call_48h", "followup_call_series"),
    "num_procedures": ("pcp_appointment_7d", "followup_call_48h", "followup_call_series"),
    "age_band": ("home_visit", "fall_risk_assessment", "home_health_referral", "followup_call_series",
                 "followup_call_48h"),
    "payer_code": ("social_work_referral", "followup_call_48h", "followup_call_series"),
    "admission_type": ("followup_call_series", "followup_call_48h", "pcp_appointment_7d"),
    "admission_source": ("followup_call_series", "followup_call_48h", "pcp_appointment_7d"),
    "medical_specialty": ("specialist_referral", "followup_call_48h", "followup_call_series"),
    "gender": ("followup_call_48h", "followup_call_series"),
    "race": ("followup_call_48h", "followup_call_series"),
}


@dataclass
class Candidate:
    type: str
    priority: str
    weight: int                       # importance within the same priority (higher first)
    reasons: list[str]
    linked: list[str]
    query: str
    description: str | None = None
    title: str | None = None
    action: str = ""                  # what the action achieves (second half of the rationale)
    protect: bool = False             # never dropped by the size cap
    hits: list[Hit] = field(default_factory=list)


def _call_focus(context: PatientContext) -> str:
    focus: list[str] = []
    if cx.has_condition(context, "heart_failure"):
        focus.append("daily weight, breathlessness and swelling")
    elif cx.has_condition(context, *cx.HEART):
        focus.append("chest symptoms and breathlessness")
    if cx.has_condition(context, *cx.LUNG):
        focus.append("breathing, sputum and inhaler use")
    if cx.flag(context, "on_insulin") or cx.on_sulfonylurea(context):
        focus.append("glucose readings and any low blood sugar")
    elif cx.has_condition(context, "diabetes"):
        focus.append("glucose readings")
    if cx.has_condition(context, "kidney"):
        focus.append("fluid intake, urine output and swelling")
    if cx.has_condition(context, "injury", "wound", "bone_joint"):
        focus.append("pain, the wound and mobility")
    return join_list(focus[:3])


def _candidates(context: PatientContext) -> list[Candidate]:
    f = context["features"]
    tier = cx.tier(context)
    rank = cx.tier_rank(context)
    age = cx.age(context)
    inpatient = int(f.get("number_inpatient") or 0)
    emergency = int(f.get("number_emergency") or 0)
    n_meds = int(f.get("num_medications") or 0)
    los = int(f.get("time_in_hospital") or 0)
    n_dx = int(f.get("number_diagnoses") or 0)
    a1c = str(f.get("a1c_result") or "NotMeasured")
    glucose = str(f.get("max_glu_serum") or "NotMeasured")
    flag = lambda name: cx.flag(context, name)  # noqa: E731
    insulin = cx.medication_status(context, "insulin")
    changed = cx.changed_meds(context)
    changed_names = [m["name"] for m in changed]
    med_change = bool(f.get("med_change")) or bool(changed)
    sulfonylureas = cx.on_sulfonylurea(context)
    kidney = cx.has_condition(context, "kidney")
    home = flag("discharged_home")
    out: list[Candidate] = []
    focus = _call_focus(context)
    focus_text = f" Ask specifically about {focus}." if focus else ""
    # Transfer to another care facility: the call doubles as a warm handover to that facility.
    facility = not home and not flag("ama_discharge")
    disposition = str(context["encounter"].get("discharge_disposition") or "another care facility")
    handover_text = (f" Because the patient goes to a care facility ({disposition.lower()}), also phone the "
                     "receiving facility to confirm that the medication list, follow-up dates and warning signs "
                     "arrived.") if facility else ""
    handover_link = ["discharge_disposition"] if facility else []
    handover_query = " warm handover receiving facility transferred" if facility else ""

    # ---- follow-up calls -------------------------------------------------------------------
    util_reasons = []
    if inpatient >= 1:
        util_reasons.append(f"{plural(inpatient, 'inpatient admission')} in the past year")
    if emergency >= 1:
        util_reasons.append(f"{plural(emergency, 'emergency visit')} in the past year")
    if rank >= 1 and (tier == "critical" or flag("frequent_admissions") or flag("frequent_ed")):
        reasons = list(util_reasons) or []
        if tier == "critical":
            reasons.append("critical risk tier")
        if facility:
            reasons.append("transfer to a care facility")
        out.append(Candidate(
            "followup_call_series", "urgent" if tier == "critical" else "high", 100, reasons,
            ["number_inpatient", "number_emergency", "frequent_admissions", "frequent_ed"] + handover_link,
            "follow-up call series day 2 7 14 30 frequent prior admissions emergency visits one coordinator" + handover_query,
            description=("Structured calls on day 2, 7, 14 and 30 after discharge by one named coordinator: "
                         "symptoms, medicines obtained and understood, appointments and warning signs."
                         + focus_text + handover_text),
            action="a call series keeps one coordinator in contact across the whole 30-day window",
            protect=True))
    elif rank >= 1:
        reasons = [f"{tier} risk tier"] + util_reasons
        if facility:
            reasons.append("transfer to a care facility")
        out.append(Candidate(
            "followup_call_48h", "high" if rank >= 2 else "routine", 100, reasons,
            ["number_inpatient", "number_emergency"] + handover_link,
            "structured follow-up phone call within 48 hours of discharge who is called and when" + handover_query,
            description=("Structured call within 48 hours of discharge: symptoms, medicines obtained and "
                         "understood, appointments confirmed, warning signs reviewed." + focus_text + handover_text),
            action="early phone contact finds medication problems and warning signs while they can still be fixed at home",
            protect=True))

    # ---- medication reconciliation -----------------------------------------------------------
    med_reasons = []
    if n_meds >= 15:
        med_reasons.append(f"{n_meds} medications during the stay")
    elif n_meds >= 10 and rank >= 1:
        med_reasons.append(f"{n_meds} medications during the stay")
    if insulin in ("Up", "Down"):
        med_reasons.append(f"insulin dose {'increased' if insulin == 'Up' else 'decreased'}")
    other_changed = [name for name in changed_names if name != "insulin"]
    if other_changed:
        med_reasons.append(f"{join_list(other_changed)} dose changed")
    elif med_change and insulin not in ("Up", "Down"):
        med_reasons.append("diabetes medication changed during the stay")
    if kidney and any(name in cx.METFORMIN_CONTAINING for name in cx.med_names(context)):
        med_reasons.append("metformin with a kidney diagnosis")
    if rank >= 2 and not med_reasons:
        med_reasons.append(f"{tier} risk tier")
    if med_reasons and (rank >= 1 or n_meds >= 15 or insulin in ("Up", "Down")):
        urgent = rank >= 2 and (n_meds >= 15 or insulin in ("Up", "Down"))
        pieces = [f"Reconcile all {n_meds} medications before discharge"]
        if insulin in ("Up", "Down"):
            pieces.append(f"confirm the {'increased' if insulin == 'Up' else 'decreased'} insulin dose with the prescriber")
        if kidney and any(name in cx.METFORMIN_CONTAINING for name in cx.med_names(context)):
            pieces.append("check kidney function for metformin")
        if sulfonylureas and age >= 65:
            pieces.append(f"highlight {join_list(sulfonylureas)} (sulfonylurea) for prescriber review")
        query = "pharmacist medication reconciliation mandatory before discharge"
        query += " insulin change high-risk medicine" if insulin in ("Up", "Down") else ""
        query += " polypharmacy 15 or more medicines" if n_meds >= 15 else ""
        out.append(Candidate(
            "medication_reconciliation", "urgent" if urgent else "high", 95, med_reasons,
            ["num_medications", "med_change", "insulin", "oral_diabetes_meds", "polypharmacy"], query,
            description="; ".join(pieces) + ". Give one written list with new, changed and stopped medicines marked.",
            action="pharmacist-led reconciliation resolves discrepancies before they cause harm"))

    # ---- insulin teaching ----------------------------------------------------------------------
    if flag("on_insulin") and (insulin in ("Up", "Down") or flag("poor_glycemic_control") or rank >= 2):
        reasons = []
        if insulin in ("Up", "Down"):
            reasons.append(f"insulin dose {'increased' if insulin == 'Up' else 'decreased'} during the stay")
        else:
            reasons.append("on insulin")
        if flag("poor_glycemic_control"):
            reasons.append("poor glycemic control (" + (f"HbA1c {a1c}" if a1c == ">8" else f"glucose {glucose}") + ")")
        if age >= 75:
            reasons.append(f"age {age}")
        out.append(Candidate(
            "insulin_teaching", "high" if insulin in ("Up", "Down") or rank >= 2 else "routine", 90, reasons,
            ["insulin", "a1c_result", "max_glu_serum", "on_insulin", "poor_glycemic_control"],
            "insulin teach-back session new start or changed dose injection technique low blood sugar",
            description=("Nurse-led teach-back before discharge: injection technique, timing with meals, glucose "
                         "monitoring, and recognising and treating low blood sugar. Involve the caregiver if the "
                         "patient cannot demonstrate reliably."),
            action="a supervised teach-back confirms the patient can carry out the regimen written on the prescription"))

    # ---- primary care visit --------------------------------------------------------------------
    if rank >= 2 or (rank == 1 and (n_dx >= 9 or flag("long_stay"))):
        reasons = [f"{tier} risk tier"]
        if flag("long_stay"):
            reasons.append(f"{los}-day stay")
        if n_dx >= 9:
            reasons.append(f"{n_dx} recorded diagnoses")
        out.append(Candidate(
            "pcp_appointment_7d", "high" if rank >= 2 else "routine", 85, reasons,
            ["time_in_hospital", "number_diagnoses"],
            "primary care visit within 7 days of discharge booked before the patient leaves target timings",
            description=("Book and confirm a primary care visit within 7 days of discharge and send the discharge "
                         "summary to the practice ahead of the visit. Confirm transport."),
            action="a visit within 7 days lets a clinician review symptoms, medicines and pending results early"))

    # ---- senior review --------------------------------------------------------------------------
    if cx.is_inpatient(context) and (tier == "critical" or (flag("ama_discharge") and rank >= 2)
                                     or (inpatient >= 3 and rank >= 2)):
        reasons = []
        if tier == "critical":
            reasons.append("critical risk tier")
        if inpatient >= 3:
            reasons.append(f"{inpatient} admissions in the past year")
        if flag("ama_discharge"):
            reasons.append("leaving against medical advice")
        out.append(Candidate(
            "clinician_discharge_review", "urgent", 80, reasons,
            ["number_inpatient", "time_in_hospital", "ama_discharge", "discharge_disposition"],
            "senior clinician discharge readiness review critical risk stable pending results",
            description=("Attending confirms discharge readiness in person: clinical stability, pending results "
                         "with an owner, reconciled medicines and a dated first follow-up contact."),
            action="a discharge readiness review closes gaps before a very-high-risk patient leaves"))

    # ---- home visit -----------------------------------------------------------------------------
    hv_reasons = []
    if home and rank >= 2:
        if tier == "critical":
            hv_reasons.append("critical risk tier")
        if flag("frequent_admissions") and (flag("lives_alone") or flag("no_caregiver")):
            hv_reasons.append(f"{inpatient} admissions in the past year while "
                              + ("living alone" if flag("lives_alone") else "having no caregiver"))
        if age >= 75 and flag("long_stay"):
            hv_reasons.append(f"age {age} with a {los}-day stay")
        if insulin in ("Up", "Down") and (flag("lives_alone") or age >= 75) and not hv_reasons:
            hv_reasons.append("changed insulin dose with limited support at home")
    if hv_reasons:
        if flag("lives_alone") and not any("alone" in r for r in hv_reasons):
            hv_reasons.append("lives alone")
        out.append(Candidate(
            "home_visit", "urgent" if tier == "critical" else "high", 78, hv_reasons,
            ["number_inpatient", "age_band", "discharge_disposition", "lives_alone", "no_caregiver"],
            "who should receive a nurse home visit within 72 hours criteria lives alone prior admissions",
            description=("Transitional-care nurse visit within 72 hours: vitals and symptom review, medicines in "
                         "the home checked against the reconciled list, home safety, caregiver understanding."),
            action="a home visit within 72 hours checks symptoms, medicines and safety where problems actually arise"))

    # ---- specialist ------------------------------------------------------------------------------
    spec = cx.specialist_key(context)
    if spec and rank >= 1:
        label = cx.SPECIALISTS[spec]
        dx = cx.primary_diagnosis(context)
        queries = {
            "heart": "cardiology heart failure clinic appointment within 14 days after discharge",
            "lung": "pulmonology appointment within 14 days COPD respiratory follow-up",
            "kidney": "nephrology appointment within 14 days kidney function repeat blood test",
            "diabetes": "endocrinology referral poor glycemic control HbA1c above 8 clinic visit",
            "surgery": "fracture clinic surgical review wound follow-up date",
        }
        reasons = [f"primary diagnosis {dx}" if spec != "diabetes" else "poorly controlled diabetes or an insulin change"]
        if flag("frequent_admissions"):
            reasons.append(f"{inpatient} admissions in the past year")
        out.append(Candidate(
            "specialist_referral", "high" if rank >= 2 else "routine", 75, reasons,
            ["primary_diagnosis", "secondary_diagnoses", "a1c_result", "medical_specialty"], queries[spec],
            title=f"{label.split(' / ')[0]} follow-up within 14 days",
            description=f"Book a {label} appointment within 14 days of discharge and send the discharge summary ahead.",
            action="condition-specific follow-up within 14 days reviews whether treatment changes are working"))

    # ---- medication review call ------------------------------------------------------------------
    if med_change and rank >= 2:
        reasons = ["regimen changed during the stay" + (f" ({join_list(changed_names)})" if changed_names else "")]
        out.append(Candidate(
            "medication_review_call", "high" if insulin in ("Up", "Down") else "routine", 70, reasons,
            ["med_change", "insulin", "num_medications", "oral_diabetes_meds"],
            "medication adherence review call around day 5 after a regimen change prescriptions filled",
            description=("Pharmacist call around day 5: prescriptions filled, the changed regimen taken as written, "
                         "side effects, and any low blood sugar. Pass problems to the prescriber the same day."),
            action="a day-5 medication review call catches adherence problems during the known risk period after a change"))

    # ---- diabetes education -----------------------------------------------------------------------
    if flag("poor_glycemic_control") or a1c == ">7" or glucose == ">200":
        level = f"HbA1c {a1c}" if a1c in (">7", ">8") else f"serum glucose {glucose}"
        out.append(Candidate(
            "diabetes_education", "high" if flag("poor_glycemic_control") and rank >= 2 else "routine", 68,
            [f"{level} shows glucose control above target"],
            ["a1c_result", "max_glu_serum", "diabetes_med", "poor_glycemic_control"],
            "referral to diabetes self-management education HbA1c above 8 percent sick-day rules",
            description=("Refer to a diabetes educator within 7 to 14 days: self-monitoring, sick-day rules, diet "
                         "and foot care. Confirm the patient has a meter and supplies before discharge."),
            action="structured self-management education is the recommended response to poor control"))

    # ---- social work ------------------------------------------------------------------------------
    social = []
    if flag("transport_barrier"):
        social.append("transport barrier")
    if flag("ama_discharge"):
        social.append("leaving against medical advice")
    if flag("lives_alone") and flag("no_caregiver"):
        social.append("lives alone with no caregiver")
    if str(f.get("payer_code")) in cx.UNINSURED_PAYERS:
        social.append("no insurance cover recorded")
    if social and (rank >= 1 or flag("transport_barrier") or flag("ama_discharge")):
        urgent_social = flag("transport_barrier") or flag("ama_discharge")
        out.append(Candidate(
            "social_work_referral", "high" if urgent_social and rank >= 1 else "routine", 66, social,
            ["transport_barrier", "lives_alone", "no_caregiver", "payer_code", "ama_discharge"]
            + (["discharge_disposition"] if flag("ama_discharge") else []),
            "when to refer to social work transport barrier lives alone no caregiver cost of medicines"
            + (" against medical advice" if flag("ama_discharge") else ""),
            description=("Social worker assesses " + join_list(social) + " before discharge and links the patient to "
                         "transport, medicine-cost and community support; record what was arranged."),
            action="social barriers are not model inputs and must be addressed directly for the plan to work"))

    # ---- telemonitoring ----------------------------------------------------------------------------
    if rank >= 2 and home:
        tele = None
        if cx.has_condition(context, "heart_failure"):
            tele = ("heart failure", "daily weight", "remote monitoring of daily weight heart failure alerts to the nurse")
        elif cx.has_condition(context, "copd"):
            tele = ("COPD", "oxygen saturation and symptoms", "remote monitoring of oxygen saturation COPD high risk")
        elif tier == "critical" and insulin == "Up" and flag("poor_glycemic_control"):
            tele = ("an insulin increase with poor control", "glucose readings",
                    "remote glucose monitoring considered for patients at critical risk after an insulin change")
        if tele:
            out.append(Candidate(
                "telemonitoring", "routine", 60, [f"{tele[0]} at {tier} risk"],
                ["primary_diagnosis", "secondary_diagnoses", "insulin"], tele[2],
                title=f"Remote monitoring of {tele[1]}",
                description=f"Enrol in remote monitoring of {tele[1]} with alert thresholds reviewed by the nurse daily.",
                action="remote readings show deterioration days before the patient would call"))

    # ---- home health --------------------------------------------------------------------------------
    disposition_id = int(f.get("discharge_disposition_id") or 1)
    if rank >= 2 and home and disposition_id != 6 and age >= 75 and (flag("long_stay") or flag("no_caregiver")):
        reasons = [f"age {age}"]
        if flag("long_stay"):
            reasons.append(f"{los}-day stay")
        if flag("no_caregiver"):
            reasons.append("no caregiver at home")
        out.append(Candidate(
            "home_health_referral", "routine", 58, reasons,
            ["age_band", "time_in_hospital", "no_caregiver", "discharge_disposition"],
            "home health referral ongoing skilled nursing older adults long stay no caregiver functional decline",
            description="Refer to a home health agency for skilled nursing or therapy at home; confirm the first visit date.",
            action="ongoing home nursing supports patients whose function declined during a long stay"))

    # ---- fall risk -----------------------------------------------------------------------------------
    bone = cx.has_condition(context, "injury", "bone_joint")
    if (age >= 75 and (flag("polypharmacy") or flag("long_stay") or bone)) or (age >= 65 and bone):
        reasons = [f"age {age}"]
        if flag("polypharmacy"):
            reasons.append(f"{n_meds} medications")
        if flag("long_stay"):
            reasons.append(f"{los}-day stay")
        if bone:
            reasons.append("an injury or bone and joint diagnosis")
        out.append(Candidate(
            "fall_risk_assessment", "high" if bone and rank >= 2 else "routine", 55, reasons,
            ["age_band", "num_medications", "time_in_hospital", "polypharmacy", "elderly"],
            "who should have a fall-risk assessment before discharge older adults polypharmacy home safety plan",
            description="Standardised fall-risk screen before discharge with a home safety checklist and walking-aid review.",
            action="a fall in the weeks after discharge is a preventable cause of readmission"))

    # ---- teach-back -----------------------------------------------------------------------------------
    if rank >= 1 or flag("non_english_speaker") or tier == "low":
        language = str(context["patient"].get("preferred_language") or "en")
        reasons = []
        if flag("non_english_speaker"):
            reasons.append("preferred language is not English")
        if n_dx >= 8:
            reasons.append(f"{n_dx} diagnoses to explain")
        if med_change:
            reasons.append("medicines changed during the stay")
        if not reasons:
            reasons.append("standard discharge teaching" if tier == "low" else f"{tier} risk tier")
        out.append(Candidate(
            "discharge_teach_back", "high" if flag("non_english_speaker") and rank >= 2 else "routine",
            52 if flag("non_english_speaker") else 40, reasons,
            ["number_diagnoses", "non_english_speaker", "med_change"],
            "teach-back method plain-language written discharge instructions preferred language interpreter",
            description=("Review the plain-language going-home plan"
                         + (f" in the patient's preferred language ({language}) with an interpreter" if language != "en" else "")
                         + " and confirm understanding of medicines, warning signs and appointments by teach-back."),
            action="teach-back confirms the plan was understood rather than assuming it",
            protect=tier == "low"))
    return out


def _evidence(candidate: Candidate) -> list[Hit]:
    item = CATALOG_BY_TYPE[candidate.type]
    hits = get_kb().search(candidate.query, k=3)
    if not hits or hits[0].score < RETRIEVAL_FLOOR:
        hits = get_kb().search(" ".join(item["kb_tags"]) + " " + item["label"], k=3)
    return [hit for hit in hits if hit.score >= RETRIEVAL_FLOOR][:1]


def _build(candidate: Candidate, context: PatientContext, book: CitationBook,
           source: str = "rules") -> RecommendedIntervention:
    item = CATALOG_BY_TYPE[candidate.type]
    increasing = {d["feature"] for d in cx.increasing_drivers(context)}
    flags = context.get("flags", {})
    linked: list[str] = []
    for key in candidate.linked:
        if (key in DRIVER_FEATURES and key in increasing) or (key not in DRIVER_FEATURES and flags.get(key)):
            if key not in linked:
                linked.append(key)
    candidate.hits = candidate.hits or _evidence(candidate)
    reason_text = join_list(candidate.reasons)
    reason_text = reason_text[:1].upper() + reason_text[1:] if reason_text else "Risk profile"
    marker = f" {book.marker(candidate.hits[0])}" if candidate.hits else ""
    rationale = f"{reason_text}: {candidate.action or item['description'][:1].lower() + item['description'][1:]}{marker}."
    description = candidate.description or item["description"]
    if not cx.is_inpatient(context):      # the patient is already home: "before discharge" no longer applies
        description = description.replace("before discharge", "as soon as possible (the patient is already home)")
    return {
        "type": candidate.type, "title": candidate.title or item["label"],
        "description": description, "rationale": rationale,
        "priority": candidate.priority,  # type: ignore[typeddict-item]
        "linked_drivers": linked, "owner_role": item["owner_role"],
        "due_in_days": int(item["schedule_offsets_days"][0]), "citations": [],
        "source": source,  # type: ignore[typeddict-item]
    }


def link_drivers(interventions: list[RecommendedIntervention], context: PatientContext) -> None:
    """Make sure every risk-increasing driver points at the intervention that responds to it,
    when such an intervention is in the plan (no interventions are added here)."""
    by_type = {item["type"]: item for item in interventions}
    for drv in cx.increasing_drivers(context):
        feature = drv["feature"]
        if any(feature in item["linked_drivers"] for item in interventions):
            continue
        for candidate_type in DRIVER_RESPONSES.get(feature, ()):
            if candidate_type in by_type:
                by_type[candidate_type]["linked_drivers"].append(feature)
                break


def sort_interventions(interventions: list[RecommendedIntervention]) -> list[RecommendedIntervention]:
    order = {item_type: index for index, item_type in enumerate(CATALOG_BY_TYPE)}
    return sorted(interventions, key=lambda item: (PRIORITY_RANK.get(item["priority"], 3),
                                                   item["due_in_days"], order.get(item["type"], 99)))


def draft_interventions(context: PatientContext, book: CitationBook) -> list[RecommendedIntervention]:
    """Unresolved interventions (rationales contain citation markers)."""
    tier = cx.tier(context)
    candidates = _candidates(context)
    candidates.sort(key=lambda c: (PRIORITY_RANK[c.priority], -c.weight))
    cap = TIER_CAP.get(tier, 3)
    kept = candidates[:cap]
    for candidate in candidates[cap:]:
        if candidate.protect and candidate not in kept:
            kept[-1] = candidate
    seen: set[str] = set()
    interventions: list[RecommendedIntervention] = []
    for candidate in kept:
        if candidate.type in seen:
            continue
        seen.add(candidate.type)
        interventions.append(_build(candidate, context, book))
    link_drivers(interventions, context)
    return interventions


def finalize(interventions: list[RecommendedIntervention], book: CitationBook) -> list[RecommendedIntervention]:
    """Resolve markers to ``[C#]`` and attach the citations each rationale refers to."""
    out: list[RecommendedIntervention] = []
    for item in sort_interventions(interventions):
        resolved = book.resolve(dict(item))
        resolved["citations"] = book.cited(resolved["rationale"], resolved["description"])
        resolved["linked_drivers"] = list(dict.fromkeys(resolved["linked_drivers"]))
        out.append(resolved)  # type: ignore[arg-type]
    return out


def recommend(context: PatientContext, book: CitationBook | None = None) -> list[RecommendedIntervention]:
    book = book or CitationBook()
    return finalize(draft_interventions(context, book), book)


# --------------------------------------------------------------------------------------
# Revision support (used by the planner when the safety critic asks for changes)
# --------------------------------------------------------------------------------------


def _applicable(intervention_type: str, context: PatientContext) -> bool:
    f = context["features"]
    if intervention_type == "insulin_teaching":
        return cx.flag(context, "on_insulin")
    if intervention_type in ("home_visit", "home_health_referral", "telemonitoring"):
        if not cx.flag(context, "discharged_home"):
            return False
        return not (intervention_type == "home_health_referral" and int(f.get("discharge_disposition_id") or 1) == 6)
    if intervention_type == "social_work_referral":
        return any(cx.flag(context, name) for name in ("ama_discharge", "transport_barrier", "lives_alone", "no_caregiver"))
    if intervention_type == "specialist_referral":
        return cx.specialist_key(context) is not None
    if intervention_type == "clinician_discharge_review":
        return cx.tier_rank(context) >= 2 and cx.is_inpatient(context)
    return True


_REVISION_QUERIES = {
    "medication_reconciliation": "pharmacist medication reconciliation mandatory before discharge",
    "medication_review_call": "medication adherence review call around day 5 after a regimen change",
    "insulin_teaching": "insulin teach-back session changed dose low blood sugar",
    "diabetes_education": "referral to diabetes self-management education HbA1c above 8 percent",
    "home_health_referral": "home health referral ongoing skilled nursing functional decline",
    "home_visit": "who should receive a nurse home visit within 72 hours",
    "social_work_referral": "when to refer to social work discharge against medical advice barriers",
    "clinician_discharge_review": "senior clinician discharge readiness review",
    "pcp_appointment_7d": "primary care visit within 7 days long hospital stay bring the first visit forward",
    "fall_risk_assessment": "fall-risk assessment before discharge long stay loss of mobility",
    "specialist_referral": "specialist follow-up within 14 days main condition",
    "followup_call_48h": "structured follow-up phone call within 48 hours of discharge",
    "followup_call_series": "follow-up call series day 2 7 14 30",
    "discharge_teach_back": "teach-back plain-language discharge instructions",
    "telemonitoring": "remote monitoring high risk alerts to the nurse",
}


def addition_for_driver(feature: str, context: PatientContext, existing: set[str],
                        book: CitationBook) -> RecommendedIntervention | None:
    """Pick and build the intervention that responds to an unaddressed driver."""
    drv = cx.driver(context, feature)
    for intervention_type in DRIVER_RESPONSES.get(feature, ()):
        if intervention_type in existing or not _applicable(intervention_type, context):
            continue
        label = drv["label"] if drv else feature.replace("_", " ")
        value = f" ({drv['value']})" if drv and drv.get("value") else ""
        candidate = Candidate(
            intervention_type, "high" if cx.tier_rank(context) >= 2 else "routine", 50,
            [f"{label}{value} is a top modifiable risk driver that the first draft left unaddressed"],
            [feature], _REVISION_QUERIES.get(intervention_type, CATALOG_BY_TYPE[intervention_type]["label"]),
            action="added after the safety review so that every modifiable top driver has a response")
        return _build(candidate, context, book)
    return None


def early_contact(context: PatientContext, book: CitationBook) -> RecommendedIntervention:
    candidate = Candidate(
        "followup_call_48h", "high", 100, [f"{cx.tier(context)} risk tier without a contact in the first 48 hours"],
        ["number_inpatient", "number_emergency"], _REVISION_QUERIES["followup_call_48h"],
        action="added after the safety review: every high-risk patient needs phone contact within 48 hours")
    return _build(candidate, context, book)


# --------------------------------------------------------------------------------------
# Plan header
# --------------------------------------------------------------------------------------


def plan_goals(context: PatientContext, interventions: list[RecommendedIntervention]) -> list[str]:
    types = {item["type"] for item in interventions}
    goals = ["No unplanned readmission within 30 days of discharge"]
    if types & {"followup_call_48h", "followup_call_series"}:
        goals.append("First phone contact within 48 hours of discharge")
    if "medication_reconciliation" in types:
        goals.append("Medication list reconciled and explained before discharge")
    if "insulin_teaching" in types:
        goals.append("Patient or caregiver demonstrates the insulin regimen and low blood sugar response by teach-back")
    if "pcp_appointment_7d" in types:
        goals.append("Primary care visit completed within 7 days")
    if "specialist_referral" in types:
        goals.append("Specialist follow-up completed within 14 days")
    if types & {"social_work_referral", "home_visit", "home_health_referral"}:
        goals.append("Support at home confirmed before the patient leaves")
    goals.append("Patient can name the warning signs and who to call")
    return goals[:6]


def plan_summary(context: PatientContext, interventions: list[RecommendedIntervention]) -> str:
    tier = cx.tier(context)
    top = cx.increasing_drivers(context)[:3]
    driver_text = join_list([f"{d['label'].lower()} ({d['value']})" for d in top]) or "the overall risk profile"
    urgent = [item["title"] for item in interventions if item["priority"] == "urgent"]
    intensity = {"critical": "intensive transitional care", "high": "enhanced transitional care",
                 "moderate": "light-touch follow-up", "low": "standard discharge support"}[tier]
    summary = f"{tier.capitalize()} readmission risk driven mainly by {driver_text}. Recommend {intensity}: " \
              f"{plural(len(interventions), 'intervention')}"
    summary += f", starting with {join_list([t[:1].lower() + t[1:] for t in urgent[:3]])}." if urgent else "."
    social = [label for name, label in (("lives_alone", "lives alone"), ("transport_barrier", "has a transport barrier"),
                                        ("non_english_speaker", "prefers a language other than English"))
              if cx.flag(context, name)]
    if social:
        summary += f" Context outside the model: the patient {join_list(social)}."
    summary += " Draft for clinician review."
    return summary


def summarize(context: PatientContext, interventions: list[RecommendedIntervention]) -> dict[str, Any]:
    """Deterministic plan header. Re-uses the ``[C#]`` ids already present on the interventions."""
    lines = []
    citations: dict[str, Any] = {}
    for item in interventions:
        owner = str(item["owner_role"]).replace("_", " ")
        when = "before discharge" if item["due_in_days"] == 0 else f"day {item['due_in_days']}"
        lines.append(f"- **{item['title']}** ({item['priority']}, {owner}, {when}): {item['rationale']}")
        for citation in item.get("citations") or []:
            citations.setdefault(citation["id"], citation)
    unlinked = [d for d in cx.increasing_drivers(context)[:3]
                if not any(d["feature"] in item["linked_drivers"] for item in interventions)]
    if unlinked:
        fixed = [d["label"].lower() for d in unlinked if d["feature"] not in MODIFIABLE_DRIVER_FEATURES]
        if fixed:
            lines.append(f"- Not directly modifiable: {join_list(fixed)}. These are answered with closer follow-up "
                         "rather than a specific intervention.")
    ordered = sorted(citations.values(), key=lambda c: int(str(c["id"]).lstrip("C") or 0))
    return {"summary": plan_summary(context, interventions), "rationale": "\n".join(lines),
            "goals": plan_goals(context, interventions), "citations": ordered}
