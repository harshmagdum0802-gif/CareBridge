"""Human-readable risk drivers: labels, display values and one-sentence explanations.

Contributions themselves are computed in predictor.py (exact additive log-odds); this
module only turns (feature key, patient features, signed contribution) into display text.
Internal to app.ml.
"""
from __future__ import annotations

from typing import Any, Final, Mapping

from app.common import codes
from app.contracts import DRIVER_FEATURES, MODIFIABLE_DRIVER_FEATURES, RiskDriver

DRIVER_LABELS: Final[dict[str, str]] = {
    "number_inpatient": "Prior inpatient admissions",
    "number_emergency": "Prior emergency visits",
    "number_outpatient": "Prior outpatient visits",
    "time_in_hospital": "Length of stay",
    "num_medications": "Number of medications",
    "num_lab_procedures": "Lab tests during stay",
    "num_procedures": "Procedures during stay",
    "number_diagnoses": "Number of diagnoses",
    "primary_diagnosis": "Primary diagnosis",
    "secondary_diagnoses": "Secondary diagnoses",
    "a1c_result": "HbA1c result",
    "max_glu_serum": "Glucose serum test",
    "insulin": "Insulin",
    "oral_diabetes_meds": "Other diabetes medications",
    "med_change": "Medication change during stay",
    "diabetes_med": "Diabetes medication prescribed",
    "age_band": "Age",
    "gender": "Gender",
    "race": "Race",
    "payer_code": "Insurance / payer",
    "admission_type": "Admission type",
    "admission_source": "Admission source",
    "medical_specialty": "Admitting specialty",
    "discharge_disposition": "Discharge destination",
}

#: Labels of the PatientFeatures keys (used by the what-if change list).
FEATURE_LABELS: Final[dict[str, str]] = {
    "race": "Race",
    "gender": "Gender",
    "age_band": "Age band",
    "admission_type_id": "Admission type",
    "discharge_disposition_id": "Discharge destination",
    "admission_source_id": "Admission source",
    "time_in_hospital": "Length of stay",
    "payer_code": "Insurance / payer",
    "medical_specialty": "Admitting specialty",
    "num_lab_procedures": "Lab tests during stay",
    "num_procedures": "Procedures during stay",
    "num_medications": "Number of medications",
    "number_outpatient": "Prior outpatient visits",
    "number_emergency": "Prior emergency visits",
    "number_inpatient": "Prior inpatient admissions",
    "diag_1": "Primary diagnosis",
    "diag_2": "Secondary diagnosis",
    "diag_3": "Additional diagnosis",
    "number_diagnoses": "Number of diagnoses",
    "max_glu_serum": "Glucose serum test",
    "a1c_result": "HbA1c result",
    "medications": "Diabetes medications",
    "med_change": "Medication change during stay",
    "diabetes_med": "Diabetes medication prescribed",
}

_A1C_TEXT: Final[dict[str, str]] = {
    "NotMeasured": "Not measured", "Norm": "Normal", ">7": "Above 7%", ">8": "Above 8%",
}
_GLUCOSE_TEXT: Final[dict[str, str]] = {
    "NotMeasured": "Not measured", "Norm": "Normal", ">200": "Above 200 mg/dL", ">300": "Above 300 mg/dL",
}
_STATUS_TEXT: Final[dict[str, str]] = {
    "No": "Not prescribed", "Steady": "Continued, no change", "Up": "Dose increased", "Down": "Dose decreased",
}
_STATUS_SHORT: Final[dict[str, str]] = {"Steady": "continued", "Up": "dose increased", "Down": "dose decreased"}
_NUMBER_WORDS: Final[tuple[str, ...]] = (
    "No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
)
_RACE_TEXT: Final[dict[str, str]] = {"AfricanAmerican": "African American", "Unknown": "Not recorded"}

_FACILITY_DISPOSITIONS: Final[frozenset[int]] = frozenset({2, 3, 4, 5, 15, 22, 23, 24, 27, 28, 29, 30})


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


def _count_word(count: int) -> str:
    return _NUMBER_WORDS[count] if 0 <= count < len(_NUMBER_WORDS) else str(count)


def _age_text(age_band: str) -> str:
    low, high = age_band.strip("[)").split("-")
    return f"{low}-{int(high) - 1} years"


def diagnosis_text(code: str | None) -> str:
    if not code:
        return "Not recorded"
    return f"{codes.icd9_description(code)} ({code})"


def _oral_meds(features: Mapping[str, Any]) -> dict[str, str]:
    return {name: status for name, status in features["medications"].items() if name != "insulin"}


def feature_display(key: str, value: Any) -> str:
    """Display string of one PatientFeatures value (what-if change list)."""
    if key in ("diag_1", "diag_2", "diag_3"):
        return diagnosis_text(value)
    if key == "admission_type_id":
        return codes.ADMISSION_TYPES.get(value, str(value))
    if key == "admission_source_id":
        return codes.ADMISSION_SOURCES.get(value, str(value))
    if key == "discharge_disposition_id":
        return codes.DISCHARGE_DISPOSITIONS.get(value, str(value))
    if key == "payer_code":
        return codes.PAYER_CODES.get(value, str(value))
    if key == "age_band":
        return _age_text(value)
    if key == "a1c_result":
        return _A1C_TEXT.get(value, str(value))
    if key == "max_glu_serum":
        return _GLUCOSE_TEXT.get(value, str(value))
    if key == "race":
        return _RACE_TEXT.get(value, str(value))
    if key in ("med_change", "diabetes_med"):
        return "Yes" if value else "No"
    if key == "time_in_hospital":
        return _plural(value, "day")
    if key == "medications":
        if not value:
            return "None"
        return ", ".join(f"{name} ({_STATUS_SHORT.get(status, status)})" for name, status in value.items())
    return str(value)


def driver_value(feature: str, f: Mapping[str, Any]) -> str:
    """Display value of one driver for this patient."""
    if feature == "number_inpatient":
        n = f["number_inpatient"]
        return f"{n} in the past year" if n else "None in the past year"
    if feature == "number_emergency":
        n = f["number_emergency"]
        return f"{n} in the past year" if n else "None in the past year"
    if feature == "number_outpatient":
        n = f["number_outpatient"]
        return f"{n} in the past year" if n else "None in the past year"
    if feature == "time_in_hospital":
        return _plural(f["time_in_hospital"], "day")
    if feature == "num_medications":
        return _plural(f["num_medications"], "medication")
    if feature == "num_lab_procedures":
        return _plural(f["num_lab_procedures"], "lab test")
    if feature == "num_procedures":
        n = f["num_procedures"]
        return _plural(n, "procedure") if n else "No procedures"
    if feature == "number_diagnoses":
        return _plural(f["number_diagnoses"], "diagnosis", "diagnoses")
    if feature == "primary_diagnosis":
        return diagnosis_text(f["diag_1"])
    if feature == "secondary_diagnoses":
        parts = [diagnosis_text(code) for code in (f["diag_2"], f["diag_3"]) if code]
        return "; ".join(parts) if parts else "None recorded"
    if feature == "a1c_result":
        return _A1C_TEXT[f["a1c_result"]]
    if feature == "max_glu_serum":
        return _GLUCOSE_TEXT[f["max_glu_serum"]]
    if feature == "insulin":
        return _STATUS_TEXT[f["medications"].get("insulin", "No")]
    if feature == "oral_diabetes_meds":
        oral = _oral_meds(f)
        if not oral:
            return "None"
        return ", ".join(f"{name} ({_STATUS_SHORT[status]})" for name, status in oral.items())
    if feature == "med_change":
        return "Yes" if f["med_change"] else "No"
    if feature == "diabetes_med":
        return "Yes" if f["diabetes_med"] else "No"
    if feature == "age_band":
        return _age_text(f["age_band"])
    if feature == "gender":
        return f["gender"] if f["gender"] != "Unknown" else "Not recorded"
    if feature == "race":
        return _RACE_TEXT.get(f["race"], f["race"])
    if feature == "payer_code":
        return codes.PAYER_CODES.get(f["payer_code"], f["payer_code"]) if f["payer_code"] != "Unknown" else "Not recorded"
    if feature == "admission_type":
        return codes.ADMISSION_TYPES.get(f["admission_type_id"], "Not available")
    if feature == "admission_source":
        return codes.ADMISSION_SOURCES.get(f["admission_source_id"], "Not available")
    if feature == "medical_specialty":
        return f["medical_specialty"] if f["medical_specialty"] != "Unknown" else "Not recorded"
    if feature == "discharge_disposition":
        return codes.DISCHARGE_DISPOSITIONS.get(f["discharge_disposition_id"], "Not available")
    return ""


def _direction_tail(up: bool) -> str:
    return ("which the model associates with a higher readmission risk than the average patient."
            if up else "which the model associates with a lower readmission risk than the average patient.")


def driver_explanation(feature: str, f: Mapping[str, Any], up: bool) -> str:
    """One clinician-facing sentence whose wording matches the direction of the contribution."""
    risk = "raises" if up else "lowers"

    if feature == "number_inpatient":
        n = f["number_inpatient"]
        if n == 0:
            return ("No hospital admissions in the past year lowers the estimated risk; prior admissions are the "
                    "strongest predictor in this model." if not up else
                    "No prior admissions were recorded, but combined with other recent visits the prior-use pattern "
                    "still raises the estimated risk slightly.")
        noun = "hospital admission" if n == 1 else "hospital admissions"
        if up:
            return (f"{_count_word(n)} {noun} in the past year is a strong signal of another readmission; "
                    "prior admissions are the strongest predictor in this model.")
        return f"{_count_word(n)} {noun} in the past year contributes less risk here than for the average patient."
    if feature == "number_emergency":
        n = f["number_emergency"]
        if n == 0:
            return ("No emergency visits in the past year lowers the estimated risk slightly." if not up else
                    "No emergency visits were recorded, but the overall pattern of prior visits still raises the "
                    "estimated risk slightly.")
        noun = "emergency visit" if n == 1 else "emergency visits"
        return (f"{_count_word(n)} {noun} in the past year suggests unstable health or difficulty accessing routine "
                f"care, which {risk} the estimated risk.")
    if feature == "number_outpatient":
        n = f["number_outpatient"]
        if n == 0:
            return ("No outpatient visits in the past year lowers the estimated risk slightly." if not up else
                    "No outpatient visits were recorded, but the overall pattern of prior visits still raises the "
                    "estimated risk slightly.")
        noun = "outpatient visit" if n == 1 else "outpatient visits"
        return (f"{_count_word(n)} {noun} in the past year reflects ongoing care needs, which {risk} the "
                "estimated risk.")
    if feature == "time_in_hospital":
        days = _plural(f["time_in_hospital"], "day")
        if up:
            return f"A stay of {days} is longer than typical and points to a more complex illness, which raises the estimated risk."
        return f"A stay of {days} is on the shorter side, which lowers the estimated risk."
    if feature == "num_medications":
        n = f["num_medications"]
        if up:
            extra = " (polypharmacy)" if n >= 15 else ""
            return (f"{n} medications during the stay{extra} increases the chance of side effects and of mistakes "
                    "at home, which raises the estimated risk.")
        return f"{n} medications during the stay is a comparatively simple regimen, which lowers the estimated risk."
    if feature == "num_lab_procedures":
        n = _plural(f["num_lab_procedures"], "lab test")
        return (f"{n} during the stay indicates {'more' if up else 'less'} intensive monitoring than typical, "
                f"which {risk} the estimated risk.")
    if feature == "num_procedures":
        n = f["num_procedures"]
        text = "No procedures" if n == 0 else _plural(n, "procedure")
        return f"{text} during the stay, {_direction_tail(up)}"
    if feature == "number_diagnoses":
        n = _plural(f["number_diagnoses"], "recorded diagnosis", "recorded diagnoses")
        if up:
            return f"{n} indicates several co-existing conditions, which raises the estimated risk."
        return f"{n} indicates fewer co-existing conditions than typical, which lowers the estimated risk."
    if feature == "primary_diagnosis":
        code = f["diag_1"]
        if not code:
            return f"No primary diagnosis was recorded, {_direction_tail(up)}"
        name = codes.icd9_description(code)
        if up:
            return f"Patients admitted for {name[0].lower() + name[1:]} return to hospital more often than average."
        return f"Patients admitted for {name[0].lower() + name[1:]} return to hospital less often than average."
    if feature == "secondary_diagnoses":
        names = [codes.icd9_description(code) for code in (f["diag_2"], f["diag_3"]) if code]
        if not names:
            return f"No secondary diagnoses were recorded, {_direction_tail(up)}"
        joined = " and ".join(name[0].lower() + name[1:] for name in names)
        return f"The secondary diagnoses ({joined}) are a combination {_direction_tail(up)}"
    if feature == "a1c_result":
        value = f["a1c_result"]
        if value == "NotMeasured":
            return (f"HbA1c was not measured during the stay, so long-term glucose control is unknown, which {risk} "
                    "the estimated risk.")
        if value == "Norm":
            return f"A normal HbA1c shows good long-term glucose control, which {risk} the estimated risk."
        return (f"HbA1c {_A1C_TEXT[value].lower()} was measured during the stay, so glucose control was assessed "
                f"and can be acted on, which {risk} the estimated risk.")
    if feature == "max_glu_serum":
        value = f["max_glu_serum"]
        if value == "NotMeasured":
            return f"No glucose serum test was recorded, {_direction_tail(up)}"
        if value == "Norm":
            return f"A normal glucose serum test {risk} the estimated risk."
        return f"A glucose serum result {_GLUCOSE_TEXT[value].lower()} signals poor glucose control during the stay, which {risk} the estimated risk."
    if feature == "insulin":
        status = f["medications"].get("insulin", "No")
        if status == "No":
            return f"The patient is not on insulin, which {risk} the estimated risk."
        if status == "Steady":
            return f"Insulin was continued without a dose change, which {risk} the estimated risk."
        change = "increased" if status == "Up" else "decreased"
        if up:
            return f"The insulin dose was {change} during the stay, a sign of unstable glucose control at discharge."
        return f"The insulin dose was {change} during the stay, {_direction_tail(up)}"
    if feature == "oral_diabetes_meds":
        oral = _oral_meds(f)
        if not oral:
            return f"No non-insulin diabetes medication is prescribed, which {risk} the estimated risk."
        names = ", ".join(oral)
        changed = [name for name, status in oral.items() if status != "Steady"]
        if changed:
            return (f"The non-insulin diabetes regimen ({names}) had a dose change during the stay, "
                    f"{_direction_tail(up)}")
        return f"The non-insulin diabetes regimen ({names}) was continued unchanged, {_direction_tail(up)}"
    if feature == "med_change":
        if f["med_change"]:
            return (f"Diabetes medication was changed during the stay, so the patient goes home on a new regimen, "
                    f"which {risk} the estimated risk.")
        return f"No diabetes medication was changed during the stay, which {risk} the estimated risk."
    if feature == "diabetes_med":
        if f["diabetes_med"]:
            return f"The patient is on diabetes medication, {_direction_tail(up)}"
        return f"No diabetes medication is prescribed, {_direction_tail(up)}"
    if feature == "age_band":
        return f"Patients aged {_age_text(f['age_band'])} are readmitted {'more' if up else 'less'} often than average in the training data."
    if feature == "gender":
        return f"Recorded gender has a small statistical association with readmission in the training data and {risk} the estimate slightly."
    if feature == "race":
        return (f"Recorded race has a small statistical association with readmission in the training data and {risk} "
                "the estimate slightly; it is monitored in the fairness report.")
    if feature == "payer_code":
        if f["payer_code"] == "Unknown":
            return f"The payer was not recorded, {_direction_tail(up)}"
        return f"Coverage by {codes.PAYER_CODES.get(f['payer_code'], f['payer_code'])} is a pattern {_direction_tail(up)}"
    if feature == "admission_type":
        label = codes.ADMISSION_TYPES.get(f["admission_type_id"], "Not available")
        return f"Admission type \"{label}\" is a pattern {_direction_tail(up)}"
    if feature == "admission_source":
        label = codes.ADMISSION_SOURCES.get(f["admission_source_id"], "Not available")
        return f"Admission source \"{label}\" is a pattern {_direction_tail(up)}"
    if feature == "medical_specialty":
        if f["medical_specialty"] == "Unknown":
            return f"The admitting specialty was not recorded, {_direction_tail(up)}"
        return f"Admission under {f['medical_specialty']} is a pattern {_direction_tail(up)}"
    if feature == "discharge_disposition":
        disposition = f["discharge_disposition_id"]
        label = codes.DISCHARGE_DISPOSITIONS.get(disposition, "Not available")
        if disposition == 1:
            if up:
                return "Going home without additional services is associated with a higher readmission risk for this model than the average discharge."
            return "Going home without additional services is associated with a lower readmission risk than a transfer to a care facility."
        if disposition == 7:
            return f"Leaving against medical advice means care was not completed, which {risk} the estimated risk."
        if disposition in (6, 8):
            return f"Discharge home with home health services reflects ongoing care needs, which {risk} the estimated risk."
        if disposition in _FACILITY_DISPOSITIONS:
            return (f"Discharge to another care facility ({label[0].lower() + label[1:]}) reflects ongoing care "
                    f"needs, which {risk} the estimated risk.")
        return f"Discharge destination \"{label}\" is a pattern {_direction_tail(up)}"
    return f"{DRIVER_LABELS.get(feature, feature)} is a factor {_direction_tail(up)}"


def build_driver(rank: int, feature: str, features: Mapping[str, Any], contribution: float,
                 contribution_pct: float) -> RiskDriver:
    up = contribution > 0
    return {
        "rank": rank,
        "feature": feature,
        "label": DRIVER_LABELS[feature],
        "value": driver_value(feature, features),
        "contribution": round(float(contribution), 4),
        "contribution_pct": round(float(contribution_pct), 1),
        "direction": "increases" if up else "decreases",
        "category": DRIVER_FEATURES[feature],
        "modifiable": feature in MODIFIABLE_DRIVER_FEATURES,
        "explanation": driver_explanation(feature, features, up),
    }
