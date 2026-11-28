"""Facts derived from a PatientContext that several generators share (pure functions)."""
from __future__ import annotations

from typing import Any

from app.common import codes
from app.contracts import PatientContext, RiskDriver

TIER_RANK = {"low": 0, "moderate": 1, "high": 2, "critical": 3}
SULFONYLUREAS = frozenset(name for name, cls in codes.MEDICATION_CLASSES.items() if "Sulfonylurea" in cls)
METFORMIN_CONTAINING = frozenset(name for name in codes.MEDICATION_CLASSES if "metformin" in name)
THIAZOLIDINEDIONES = frozenset(name for name, cls in codes.MEDICATION_CLASSES.items()
                               if "hiazolidinedione" in cls)
UNINSURED_PAYERS = frozenset({"UN", "SP", "FR"})


def tier(context: PatientContext) -> str:
    risk = context["risk"]
    return str(risk.get("effective_tier") or risk.get("tier") or "low")


def tier_rank(context: PatientContext) -> int:
    return TIER_RANK.get(tier(context), 0)


def flag(context: PatientContext, name: str) -> bool:
    return bool(context.get("flags", {}).get(name))


def drivers(context: PatientContext) -> list[RiskDriver]:
    return sorted(context["risk"].get("drivers") or [], key=lambda d: d.get("rank", 99))


def increasing_drivers(context: PatientContext) -> list[RiskDriver]:
    return [d for d in drivers(context) if d.get("direction") == "increases"]


def decreasing_drivers(context: PatientContext) -> list[RiskDriver]:
    return [d for d in drivers(context) if d.get("direction") == "decreases"]


def driver(context: PatientContext, feature: str) -> RiskDriver | None:
    return next((d for d in increasing_drivers(context) if d.get("feature") == feature), None)


def _code_int(code: str | None) -> int | None:
    if not code:
        return None
    text = str(code).strip().upper()
    if not text or text[0] in "VE":
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def condition_for(code: str | None, group: str | None = None) -> str:
    """Map an ICD-9 code to a plain-language condition key (see the i18n phrasebook)."""
    whole = _code_int(code)
    group = group or codes.diagnosis_group(code)
    if whole is not None:
        if whole in (428, 425):
            return "heart_failure"
        if whole == 410:
            return "heart_attack"
        if 430 <= whole <= 438:
            return "stroke"
        if 401 <= whole <= 405:
            return "kidney" if whole == 403 else "hypertension"
        if whole in (491, 492, 496):
            return "copd"
        if 480 <= whole <= 487 or whole == 507:
            return "pneumonia"
        if whole == 250:
            return "diabetes"
        if 584 <= whole <= 586:
            return "kidney"
        if 800 <= whole <= 829:
            return "injury"
        if 996 <= whole <= 999:
            return "wound"
        if 680 <= whole <= 686:
            return "infection"
    return {
        "Circulatory": "heart_disease", "Respiratory": "breathing", "Diabetes": "diabetes",
        "Genitourinary": "urinary", "Digestive": "digestive", "Injury": "injury",
        "Musculoskeletal": "bone_joint", "Neoplasms": "cancer", "Mental": "mental",
        "Infectious": "infection",
    }.get(group, "general")


def conditions(context: PatientContext) -> list[str]:
    """Condition keys in diagnosis order, de-duplicated."""
    out: list[str] = []
    for dx in context.get("diagnoses") or []:
        key = condition_for(dx.get("code"), dx.get("group"))
        if key not in out:
            out.append(key)
    return out


def has_condition(context: PatientContext, *keys: str) -> bool:
    return any(key in conditions(context) for key in keys)


def diag_groups(context: PatientContext) -> set[str]:
    return {str(dx.get("group")) for dx in context.get("diagnoses") or []}


HEART = ("heart_failure", "heart_attack", "heart_disease")
LUNG = ("copd", "pneumonia", "breathing")
KIDNEY = ("kidney",)

#: specialty key -> (clinic label for clinicians, department-style name)
SPECIALISTS = {
    "heart": "Cardiology", "lung": "Pulmonology", "kidney": "Nephrology",
    "diabetes": "Endocrinology / diabetes clinic", "surgery": "Surgical / fracture clinic",
}


def specialist_key(context: PatientContext) -> str | None:
    """Which specialist follow-up fits the diagnoses (primary diagnosis first)."""
    for key in conditions(context):
        if key in HEART:
            return "heart"
        if key in LUNG:
            return "lung"
        if key in KIDNEY:
            return "kidney"
        if key in ("injury", "wound"):
            return "surgery"
    if flag(context, "poor_glycemic_control") or medication_status(context, "insulin") in ("Up", "Down"):
        return "diabetes"
    return None


def medication_status(context: PatientContext, name: str) -> str | None:
    for med in context.get("medications") or []:
        if med.get("name") == name:
            return str(med.get("status"))
    return None


def med_names(context: PatientContext) -> list[str]:
    return [str(med.get("name")) for med in context.get("medications") or []]


def changed_meds(context: PatientContext) -> list[dict[str, Any]]:
    return [dict(med) for med in context.get("medications") or [] if med.get("status") in ("Up", "Down")]


def on_sulfonylurea(context: PatientContext) -> list[str]:
    return [name for name in med_names(context) if name in SULFONYLUREAS]


def insulin_changed(context: PatientContext) -> bool:
    return medication_status(context, "insulin") in ("Up", "Down")


def age(context: PatientContext) -> int:
    try:
        return int(context["patient"].get("age") or codes.age_band_midpoint(context["patient"]["age_band"]))
    except Exception:
        return 0


def primary_diagnosis(context: PatientContext) -> str:
    dxs = context.get("diagnoses") or []
    return str(dxs[0].get("description")) if dxs else "an unspecified condition"


def is_inpatient(context: PatientContext) -> bool:
    return context["encounter"].get("status") == "inpatient"


def describe_patient(context: PatientContext) -> str:
    patient, enc = context["patient"], context["encounter"]
    gender = str(patient.get("gender") or "")[:1].upper() or "?"
    dx = ", ".join(f"{d['description']} ({d['code']})" for d in context.get("diagnoses") or []) or "no coded diagnosis"
    return (f"{age(context)}{gender}, {enc.get('department')}, length of stay {enc.get('length_of_stay')} days, "
            f"diagnoses: {dx}")
