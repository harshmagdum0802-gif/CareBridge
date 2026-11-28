"""Hand-built PatientContext examples for the AI tests and sanity runs.

Risk numbers and drivers here are illustrative test fixtures (the AI layer never computes
them; in the application they come from the trained model through the backend)."""
from __future__ import annotations

import copy
from typing import Any

from app.common import codes
from app.contracts import DRIVER_FEATURES, EXAMPLE_FEATURES, MODIFIABLE_DRIVER_FEATURES, PatientContext


def _driver(rank: int, feature: str, label: str, value: str, contribution: float, pct: float, explanation: str) -> dict[str, Any]:
    return {"rank": rank, "feature": feature, "label": label, "value": value, "contribution": contribution,
            "contribution_pct": pct, "direction": "increases" if contribution > 0 else "decreases",
            "category": DRIVER_FEATURES[feature], "modifiable": feature in MODIFIABLE_DRIVER_FEATURES,
            "explanation": explanation}


def _medications(meds: dict[str, str]) -> list[dict[str, Any]]:
    change = {"Up": "dose increased", "Down": "dose decreased", "Steady": "continued, no change"}
    names = sorted(meds, key=lambda name: (name != "insulin", name))
    return [{"name": name, "drug_class": codes.MEDICATION_CLASSES[name], "status": meds[name],
             "change_text": change[meds[name]]} for name in names]


def _diagnoses(features: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for position, key in enumerate(("diag_1", "diag_2", "diag_3"), start=1):
        code = features.get(key)
        if code:
            out.append({"position": position, "code": code, "description": codes.icd9_description(code),
                        "group": codes.diagnosis_group(code)})
    return out


def _flags(patient: dict[str, Any], features: dict[str, Any]) -> dict[str, bool]:
    return {
        "lives_alone": bool(patient["lives_alone"]), "no_caregiver": not patient["has_caregiver"],
        "transport_barrier": bool(patient["transport_barrier"]),
        "non_english_speaker": patient["preferred_language"] != "en",
        "polypharmacy": features["num_medications"] >= 15, "ama_discharge": features["discharge_disposition_id"] == 7,
        "elderly": patient["age"] >= 75, "frequent_admissions": features["number_inpatient"] >= 2,
        "frequent_ed": features["number_emergency"] >= 2, "on_insulin": "insulin" in features["medications"],
        "poor_glycemic_control": features["a1c_result"] == ">8" or features["max_glu_serum"] == ">300",
        "long_stay": features["time_in_hospital"] >= 7,
        "discharged_home": features["discharge_disposition_id"] in codes.HOME_DISPOSITIONS,
    }


def _context(patient: dict[str, Any], features: dict[str, Any], risk: dict[str, Any], *, encounter: dict[str, Any],
             department: str) -> PatientContext:
    enc = {"id": 6241, "status": "inpatient", "department": department, "admit_date": "2026-11-22",
           "discharge_date": None, "expected_discharge_date": "2026-11-29",
           "length_of_stay": features["time_in_hospital"],
           "admission_type": codes.ADMISSION_TYPES[features["admission_type_id"]],
           "admission_source": codes.ADMISSION_SOURCES[features["admission_source_id"]],
           "discharge_disposition": codes.DISCHARGE_DISPOSITIONS[features["discharge_disposition_id"]],
           "payer": codes.PAYER_CODES.get(features["payer_code"], "Unknown"),
           "attending_clinician": "Dr. Meera Iyer", "coordinator": None}
    enc.update(encounter)
    return {
        "patient": patient, "encounter": enc, "features": features, "diagnoses": _diagnoses(features),
        "medications": _medications(features["medications"]), "risk": risk, "flags": _flags(patient, features),
        "existing_plan": None, "followup_tasks": [],
        "care_team": {"hospital_name": "CareBridge General Hospital", "callback_phone": "+91 20 5550 0100",
                      "coordinator_name": enc["coordinator"], "clinician_name": enc["attending_clinician"]},
        "today": "2026-11-28",
    }  # type: ignore[return-value]


def critical_heart_failure() -> PatientContext:
    """The contract example: 74F, heart failure + diabetes + CKD, insulin increased, 21 medicines."""
    features = copy.deepcopy(dict(EXAMPLE_FEATURES))
    patient = {"id": 6204, "mrn": "MRN-0042187", "name": "Asha Kulkarni", "first_name": "Asha", "age": 74,
               "age_band": "[70-80)", "gender": "Female", "race": "Asian", "preferred_language": "mr",
               "phone": "+91 98200 10421", "email": "asha.kulkarni@example.org", "lives_alone": True,
               "has_caregiver": False, "transport_barrier": False}
    drivers = [
        _driver(1, "number_inpatient", "Prior inpatient admissions", "3 in the past year", 0.92, 38.5,
                "Three hospital admissions in the past year is the strongest signal of another readmission."),
        _driver(2, "primary_diagnosis", "Primary diagnosis", "Heart failure (428)", 0.31, 13.0,
                "Patients admitted for heart failure return to hospital more often than average."),
        _driver(3, "insulin", "Insulin", "Dose increased", 0.18, 7.5,
                "An insulin dose change during the stay signals unstable glucose control at discharge."),
        _driver(4, "num_medications", "Number of medications", "21 during the stay", 0.15, 6.3,
                "A high number of medications is associated with a higher chance of readmission."),
        _driver(5, "number_emergency", "Prior emergency visits", "2 in the past year", 0.14, 5.9,
                "Two emergency visits in the past year add to the risk."),
        _driver(6, "time_in_hospital", "Length of stay", "7 days", 0.09, 3.8,
                "A longer stay is associated with slightly higher risk."),
        _driver(7, "discharge_disposition", "Discharge destination", "Discharged to home", -0.11, 4.6,
                "Going home without additional services is associated with slightly lower risk than a facility transfer."),
        _driver(8, "a1c_result", "HbA1c result", ">8", -0.05, 2.1,
                "A measured HbA1c is associated with slightly lower risk than an unmeasured one."),
    ]
    risk = {"probability": 0.4127, "risk_score": 41, "percentile": 98.7, "tier": "critical",
            "baseline_probability": 0.1123, "model_version": "readmit-lr-test", "drivers": drivers,
            "review_status": "pending", "effective_tier": "critical"}
    return _context(patient, features, risk, encounter={}, department="Cardiology")


def high_copd_discharged() -> PatientContext:
    """81M, COPD + pneumonia, discharged home 3 days ago, on glipizide, HbA1c not measured.
    Discharge destination is a top modifiable driver that the first plan draft does not address."""
    features = copy.deepcopy(dict(EXAMPLE_FEATURES))
    features.update({"gender": "Male", "age_band": "[80-90)", "time_in_hospital": 5, "num_medications": 16,
                     "num_lab_procedures": 44, "num_procedures": 0, "number_inpatient": 1, "number_emergency": 0,
                     "number_outpatient": 2, "diag_1": "491", "diag_2": "486", "diag_3": "250", "number_diagnoses": 8,
                     "a1c_result": "NotMeasured", "medications": {"glipizide": "Steady"}, "med_change": False,
                     "diabetes_med": True, "payer_code": "MC", "discharge_disposition_id": 1})
    patient = {"id": 51, "mrn": "MRN-0000051", "name": "Ramesh Patil", "first_name": "Ramesh", "age": 81,
               "age_band": "[80-90)", "gender": "Male", "race": "Asian", "preferred_language": "hi",
               "phone": "+91 98200 00051", "email": "ramesh.patil@example.org", "lives_alone": False,
               "has_caregiver": True, "transport_barrier": True}
    drivers = [
        _driver(1, "discharge_disposition", "Discharge destination", "Discharged to home", 0.22, 16.0,
                "For this patient profile, going home without services is associated with higher risk."),
        _driver(2, "age_band", "Age", "80 to 90 years", 0.20, 14.5, "Older age is associated with higher readmission risk."),
        _driver(3, "number_inpatient", "Prior inpatient admissions", "1 in the past year", 0.19, 13.8,
                "A hospital admission in the past year raises the risk of another one."),
        _driver(4, "num_medications", "Number of medications", "16 during the stay", 0.10, 7.2,
                "A high number of medications is associated with a higher chance of readmission."),
        _driver(5, "primary_diagnosis", "Primary diagnosis", "Chronic bronchitis (COPD) (491)", 0.08, 5.8,
                "Patients admitted for COPD return to hospital more often than average."),
        _driver(6, "number_emergency", "Prior emergency visits", "None in the past year", -0.07, 5.1,
                "No emergency visits in the past year lowers the risk slightly."),
    ]
    risk = {"probability": 0.2210, "risk_score": 22, "percentile": 88.0, "tier": "high",
            "baseline_probability": 0.1123, "model_version": "readmit-lr-test", "drivers": drivers,
            "review_status": "pending", "effective_tier": "high"}
    encounter = {"id": 7001, "status": "discharged", "admit_date": "2026-11-20", "discharge_date": "2026-11-25",
                 "expected_discharge_date": "2026-11-25", "coordinator": "Priya Nair",
                 "attending_clinician": "Dr. Arjun Rao"}
    context = _context(patient, features, risk, encounter=encounter, department="Pulmonology")
    context["followup_tasks"] = [{"id": 20411, "type": "followup_call_48h", "title": "Follow-up phone call within 48 hours",
                                  "due_at": "2026-11-27T09:00:00Z", "status": "pending", "outcome": None}]
    return context


def low_risk_elective() -> PatientContext:
    """52F, elective orthopedic stay, no diabetes medicines, low risk, English speaker."""
    features = copy.deepcopy(dict(EXAMPLE_FEATURES))
    features.update({"age_band": "[50-60)", "admission_type_id": 3, "admission_source_id": 1, "time_in_hospital": 2,
                     "num_medications": 8, "num_lab_procedures": 20, "num_procedures": 1, "number_inpatient": 0,
                     "number_emergency": 0, "number_outpatient": 1, "diag_1": "715", "diag_2": "401", "diag_3": None,
                     "number_diagnoses": 4, "a1c_result": "Norm", "medications": {}, "med_change": False,
                     "diabetes_med": False, "payer_code": "BC"})
    patient = {"id": 77, "mrn": "MRN-0000077", "name": "Laura Bennett", "first_name": "Laura", "age": 52,
               "age_band": "[50-60)", "gender": "Female", "race": "Caucasian", "preferred_language": "en",
               "phone": "+1 555 0100 077", "email": "laura.bennett@example.org", "lives_alone": False,
               "has_caregiver": True, "transport_barrier": False}
    drivers = [
        _driver(1, "number_inpatient", "Prior inpatient admissions", "None in the past year", -0.35, 30.0,
                "No hospital admissions in the past year lowers the risk."),
        _driver(2, "time_in_hospital", "Length of stay", "2 days", -0.12, 10.0, "A short stay is associated with lower risk."),
        _driver(3, "primary_diagnosis", "Primary diagnosis", "Osteoarthritis (715)", -0.10, 8.6,
                "Elective joint admissions have a lower readmission rate than average."),
        _driver(4, "number_diagnoses", "Number of diagnoses", "4 recorded", 0.03, 2.6,
                "Recorded diagnoses add slightly to the risk."),
    ]
    risk = {"probability": 0.0510, "risk_score": 5, "percentile": 14.0, "tier": "low",
            "baseline_probability": 0.1123, "model_version": "readmit-lr-test", "drivers": drivers,
            "review_status": "not_required", "effective_tier": "low"}
    return _context(patient, features, risk, encounter={"id": 7100}, department="Orthopedics")


ALL = {"critical_heart_failure": critical_heart_failure, "high_copd_discharged": high_copd_discharged,
       "low_risk_elective": low_risk_elective}
