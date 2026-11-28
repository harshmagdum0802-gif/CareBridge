"""Synthetic intervention catalog (the "small synthetic intervention table").

FROZEN, architect-owned. Imported by backend core (plan/task creation, capacity maths,
seeding) and by AI (rule engine and planner agent). Pure data, stdlib only.

`assumed_rrr` is an ASSUMED relative risk reduction for 30-day readmission when the
intervention is completed. It is a planning assumption for the bed-capacity estimate,
not a measured effect, and the UI must label it as such.
"""
from __future__ import annotations

from typing import Final, Literal, TypedDict

OwnerRole = Literal["coordinator", "clinician", "pharmacist", "nurse", "social_worker"]
TaskChannel = Literal["phone", "in_person", "video", "internal", "message"]


class InterventionCatalogItem(TypedDict):
    type: str                       # stable key, used everywhere (DB, API, AI)
    label: str
    description: str
    category: Literal["follow_up", "medication", "education", "home_care", "clinical", "social", "monitoring"]
    owner_role: OwnerRole
    channel: TaskChannel
    #: One follow-up task is created per offset, due at discharge_date + offset days
    #: (or today + offset when the patient is still inpatient and offset is 0).
    schedule_offsets_days: list[int]
    est_cost: float                 # synthetic cost per patient, in settings.CURRENCY
    est_minutes: int                # staff time per task
    assumed_rrr: float              # 0..1, see module docstring
    #: Driver features / context flags that typically trigger this intervention (hint for
    #: the rule engine and for the UI "why" chip). Feature keys are RiskDriver.feature values
    #: or the context flags listed in docs/INTERNAL_INTERFACES.md section 3.4.
    trigger_hints: list[str]
    kb_tags: list[str]              # knowledge-base tags used to retrieve supporting evidence


INTERVENTION_CATALOG: Final[list[InterventionCatalogItem]] = [
    {
        "type": "followup_call_48h",
        "label": "Follow-up phone call within 48 hours",
        "description": "Structured post-discharge call: symptoms, medications obtained and understood, appointments confirmed, red flags reviewed.",
        "category": "follow_up", "owner_role": "coordinator", "channel": "phone",
        "schedule_offsets_days": [2], "est_cost": 15.0, "est_minutes": 15, "assumed_rrr": 0.10,
        "trigger_hints": ["tier:moderate", "tier:high", "tier:critical"],
        "kb_tags": ["follow-up call", "transitional care"],
    },
    {
        "type": "followup_call_series",
        "label": "Follow-up call series (day 2, 7, 14, 30)",
        "description": "Repeated structured calls across the 30-day window for patients with frequent prior admissions or emergency visits.",
        "category": "follow_up", "owner_role": "coordinator", "channel": "phone",
        "schedule_offsets_days": [2, 7, 14, 30], "est_cost": 50.0, "est_minutes": 15, "assumed_rrr": 0.15,
        "trigger_hints": ["number_inpatient", "number_emergency", "tier:critical"],
        "kb_tags": ["follow-up call", "high utilizer", "transitional care"],
    },
    {
        "type": "medication_reconciliation",
        "label": "Pharmacist medication reconciliation",
        "description": "Pharmacist reconciles pre-admission, inpatient and discharge medication lists before discharge; resolves duplications, omissions and dose changes.",
        "category": "medication", "owner_role": "pharmacist", "channel": "in_person",
        "schedule_offsets_days": [0], "est_cost": 45.0, "est_minutes": 30, "assumed_rrr": 0.12,
        "trigger_hints": ["num_medications", "med_change", "insulin", "polypharmacy"],
        "kb_tags": ["medication reconciliation", "polypharmacy"],
    },
    {
        "type": "medication_review_call",
        "label": "Medication adherence review call (day 5)",
        "description": "Pharmacist or nurse call to confirm prescriptions were filled, doses understood and no side effects, especially after a regimen change.",
        "category": "medication", "owner_role": "pharmacist", "channel": "phone",
        "schedule_offsets_days": [5], "est_cost": 25.0, "est_minutes": 20, "assumed_rrr": 0.08,
        "trigger_hints": ["med_change", "insulin", "num_medications"],
        "kb_tags": ["medication adherence", "medication reconciliation"],
    },
    {
        "type": "insulin_teaching",
        "label": "Insulin and hypoglycemia teach-back session",
        "description": "Nurse-led teach-back on insulin dosing, injection technique, glucose monitoring and hypoglycemia recognition and treatment.",
        "category": "education", "owner_role": "nurse", "channel": "in_person",
        "schedule_offsets_days": [0], "est_cost": 30.0, "est_minutes": 30, "assumed_rrr": 0.08,
        "trigger_hints": ["insulin", "a1c_result", "max_glu_serum"],
        "kb_tags": ["insulin", "hypoglycemia", "diabetes discharge", "teach-back"],
    },
    {
        "type": "diabetes_education",
        "label": "Diabetes self-management education referral",
        "description": "Referral to a diabetes educator for self-monitoring, diet, sick-day rules and foot care.",
        "category": "education", "owner_role": "nurse", "channel": "in_person",
        "schedule_offsets_days": [7], "est_cost": 60.0, "est_minutes": 45, "assumed_rrr": 0.08,
        "trigger_hints": ["a1c_result", "max_glu_serum", "diag_group:Diabetes", "diabetes_med"],
        "kb_tags": ["diabetes discharge", "self-management", "A1C"],
    },
    {
        "type": "pcp_appointment_7d",
        "label": "Primary care appointment within 7 days",
        "description": "Book and confirm a primary care visit within 7 days of discharge; send the discharge summary to the practice.",
        "category": "follow_up", "owner_role": "coordinator", "channel": "internal",
        "schedule_offsets_days": [1], "est_cost": 10.0, "est_minutes": 10, "assumed_rrr": 0.12,
        "trigger_hints": ["tier:high", "tier:critical", "number_diagnoses", "time_in_hospital"],
        "kb_tags": ["timely follow-up", "transitional care"],
    },
    {
        "type": "specialist_referral",
        "label": "Specialist follow-up appointment within 14 days",
        "description": "Book follow-up with the condition specialist (cardiology, pulmonology, nephrology or endocrinology) according to the primary diagnosis.",
        "category": "clinical", "owner_role": "coordinator", "channel": "internal",
        "schedule_offsets_days": [3], "est_cost": 10.0, "est_minutes": 10, "assumed_rrr": 0.08,
        "trigger_hints": ["diag_group:Circulatory", "diag_group:Respiratory", "diag_group:Genitourinary", "a1c_result"],
        "kb_tags": ["heart failure", "COPD", "chronic kidney disease", "specialist follow-up"],
    },
    {
        "type": "home_visit",
        "label": "Nurse home visit within 72 hours",
        "description": "Transitional-care nurse visit at home: vitals, medication check in the home, safety assessment, caregiver education.",
        "category": "home_care", "owner_role": "nurse", "channel": "in_person",
        "schedule_offsets_days": [3], "est_cost": 120.0, "est_minutes": 60, "assumed_rrr": 0.18,
        "trigger_hints": ["tier:critical", "lives_alone", "age_band", "discharge_disposition", "number_inpatient"],
        "kb_tags": ["home visit", "transitional care", "frailty"],
    },
    {
        "type": "home_health_referral",
        "label": "Home health service referral",
        "description": "Refer to a home health agency for skilled nursing or therapy at home when functional or clinical needs persist after discharge.",
        "category": "home_care", "owner_role": "clinician", "channel": "internal",
        "schedule_offsets_days": [0], "est_cost": 20.0, "est_minutes": 15, "assumed_rrr": 0.10,
        "trigger_hints": ["age_band", "time_in_hospital", "no_caregiver", "discharge_disposition"],
        "kb_tags": ["home health", "home visit", "functional decline"],
    },
    {
        "type": "telemonitoring",
        "label": "Remote monitoring (weight, glucose or oxygen)",
        "description": "Enroll in remote monitoring with daily readings and alert thresholds for heart failure, diabetes or COPD.",
        "category": "monitoring", "owner_role": "nurse", "channel": "internal",
        "schedule_offsets_days": [1], "est_cost": 90.0, "est_minutes": 20, "assumed_rrr": 0.10,
        "trigger_hints": ["diag_group:Circulatory", "diag_group:Respiratory", "insulin"],
        "kb_tags": ["heart failure", "COPD", "telemonitoring", "daily weight"],
    },
    {
        "type": "social_work_referral",
        "label": "Social work and community resources referral",
        "description": "Social worker assesses transport, food, housing, cost-of-medication and caregiver barriers and links to community resources.",
        "category": "social", "owner_role": "social_worker", "channel": "in_person",
        "schedule_offsets_days": [0], "est_cost": 40.0, "est_minutes": 40, "assumed_rrr": 0.07,
        "trigger_hints": ["transport_barrier", "lives_alone", "no_caregiver", "payer_code", "ama_discharge"],
        "kb_tags": ["social determinants", "transportation", "caregiver"],
    },
    {
        "type": "fall_risk_assessment",
        "label": "Fall-risk assessment and home safety plan",
        "description": "Standardised fall-risk screen before discharge with a home safety checklist and mobility aid review.",
        "category": "clinical", "owner_role": "nurse", "channel": "in_person",
        "schedule_offsets_days": [0], "est_cost": 25.0, "est_minutes": 20, "assumed_rrr": 0.05,
        "trigger_hints": ["age_band", "diag_group:Injury", "diag_group:Musculoskeletal", "polypharmacy"],
        "kb_tags": ["fall risk", "home safety"],
    },
    {
        "type": "discharge_teach_back",
        "label": "Discharge teach-back with plain-language instructions",
        "description": "Nurse reviews the plain-language discharge instructions in the patient's preferred language and confirms understanding by teach-back.",
        "category": "education", "owner_role": "nurse", "channel": "in_person",
        "schedule_offsets_days": [0], "est_cost": 15.0, "est_minutes": 20, "assumed_rrr": 0.06,
        "trigger_hints": ["tier:moderate", "tier:high", "tier:critical", "non_english_speaker", "number_diagnoses"],
        "kb_tags": ["teach-back", "health literacy", "discharge instructions"],
    },
    {
        "type": "clinician_discharge_review",
        "label": "Senior clinician discharge readiness review",
        "description": "Attending reviews discharge readiness, pending results and the care plan before a very-high-risk patient leaves.",
        "category": "clinical", "owner_role": "clinician", "channel": "in_person",
        "schedule_offsets_days": [0], "est_cost": 35.0, "est_minutes": 20, "assumed_rrr": 0.08,
        "trigger_hints": ["tier:critical", "time_in_hospital", "number_inpatient", "ama_discharge"],
        "kb_tags": ["discharge readiness", "transitional care"],
    },
]

INTERVENTION_TYPES: Final[tuple[str, ...]] = tuple(item["type"] for item in INTERVENTION_CATALOG)
CATALOG_BY_TYPE: Final[dict[str, InterventionCatalogItem]] = {item["type"]: item for item in INTERVENTION_CATALOG}

#: Combined effect of several completed interventions: 1 - prod(1 - rrr_i), capped.
MAX_COMBINED_RRR: Final[float] = 0.40


def combined_rrr(types: list[str]) -> float:
    """Assumed combined relative risk reduction of a set of completed intervention types.

    >>> round(combined_rrr(["followup_call_48h", "medication_reconciliation"]), 3)
    0.208
    """
    remaining = 1.0
    for intervention_type in set(types):
        item = CATALOG_BY_TYPE.get(intervention_type)
        if item:
            remaining *= 1.0 - item["assumed_rrr"]
    return min(MAX_COMBINED_RRR, 1.0 - remaining)
