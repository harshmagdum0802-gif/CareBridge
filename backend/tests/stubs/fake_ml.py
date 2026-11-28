"""TEST-ONLY stand-ins for app.ml.features / app.ml.predictor.

They implement the signatures of docs/INTERNAL_INTERFACES.md section 1 with a tiny hand-written
logistic formula, so the backend tests are fast and do not depend on the trained artifact.
Never imported by application code: tests inject them through app.services.ml_adapter.use().
"""
from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, Mapping

from app.common import codes
from app.contracts import DRIVER_FEATURES, MODIFIABLE_DRIVER_FEATURES

MODEL_VERSION = "test-stub-1"
THRESHOLDS = {"moderate": 0.09, "high": 0.15, "critical": 0.24}
BASELINE = 0.11

FEATURE_DEFAULTS: dict[str, Any] = {
    "race": "Unknown", "gender": "Unknown", "age_band": "[60-70)", "admission_type_id": 1,
    "discharge_disposition_id": 1, "admission_source_id": 7, "time_in_hospital": 3, "payer_code": "Unknown",
    "medical_specialty": "Unknown", "num_lab_procedures": 43, "num_procedures": 1, "num_medications": 15,
    "number_outpatient": 0, "number_emergency": 0, "number_inpatient": 0, "diag_1": None, "diag_2": None,
    "diag_3": None, "number_diagnoses": 7, "max_glu_serum": "NotMeasured", "a1c_result": "NotMeasured",
    "medications": {}, "med_change": False, "diabetes_med": False,
}
_INT_RANGES = {
    "time_in_hospital": (1, 14), "num_lab_procedures": (0, 132), "num_procedures": (0, 6), "num_medications": (1, 81),
    "number_outpatient": (0, 42), "number_emergency": (0, 76), "number_inpatient": (0, 21), "number_diagnoses": (1, 16),
}
_WHAT_IF = {"time_in_hospital", "num_medications", "num_lab_procedures", "num_procedures", "number_inpatient",
            "number_emergency", "number_outpatient", "number_diagnoses", "discharge_disposition_id", "a1c_result",
            "max_glu_serum", "medications", "med_change", "diabetes_med"}


class FeatureValidationError(ValueError):
    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("; ".join(f"{key}: {value}" for key, value in errors.items()))
        self.errors = errors


class ModelNotTrainedError(RuntimeError):
    pass


def normalize_features(partial: Mapping[str, Any]) -> dict[str, Any]:
    result = {**FEATURE_DEFAULTS, **{key: value for key, value in partial.items() if key in FEATURE_DEFAULTS}}
    errors: dict[str, str] = {}
    for key, (low, high) in _INT_RANGES.items():
        try:
            result[key] = max(low, min(high, int(result[key])))
        except (TypeError, ValueError):
            errors[key] = "must be a whole number"
    for key in ("admission_type_id", "discharge_disposition_id", "admission_source_id"):
        try:
            result[key] = int(result[key])
        except (TypeError, ValueError):
            errors[key] = "must be a whole number"
    if result["age_band"] not in codes.AGE_BANDS:
        errors["age_band"] = "is not a valid age band"
    medications = result.get("medications") or {}
    if not isinstance(medications, dict):
        errors["medications"] = "must be an object"
        medications = {}
    result["medications"] = {name: status for name, status in medications.items() if status in ("Steady", "Up", "Down")}
    for key in ("diag_1", "diag_2", "diag_3"):
        result[key] = str(result[key]) if result[key] not in (None, "", "?") else None
    result["med_change"], result["diabetes_med"] = bool(result["med_change"]), bool(result["diabetes_med"])
    if errors:
        raise FeatureValidationError(errors)
    return result


def raw_row_to_features(row: Mapping[str, Any]) -> dict[str, Any]:
    def text(key: str, default: str) -> str:
        value = str(row.get(key, "") or "").strip()
        return default if value in ("", "?") else value

    partial: dict[str, Any] = {}
    for key in ("race", "payer_code", "medical_specialty"):
        if key in row:
            partial[key] = text(key, "Unknown")
    if "gender" in row:
        partial["gender"] = text("gender", "Unknown") if text("gender", "Unknown") in codes.GENDERS else "Unknown"
    if "age" in row:
        age = str(row["age"]).strip()
        partial["age_band"] = age if age.startswith("[") else codes.age_band_for(int(float(age)))
    for key in ("admission_type_id", "discharge_disposition_id", "admission_source_id", *_INT_RANGES):
        if key in row and str(row[key]).strip() not in ("", "?"):
            partial[key] = int(float(row[key]))
    for key in ("diag_1", "diag_2", "diag_3"):
        if key in row:
            partial[key] = None if str(row[key]).strip() in ("", "?") else str(row[key]).strip()
    for raw, key in (("max_glu_serum", "max_glu_serum"), ("A1Cresult", "a1c_result")):
        if raw in row:
            value = str(row[raw]).strip()
            partial[key] = "NotMeasured" if value in ("", "None", "nan", "?") else value
    partial["medications"] = {name: str(row[name]).strip() for name in codes.MEDICATION_NAMES
                              if str(row.get(name, "No") or "No").strip() in ("Steady", "Up", "Down")}
    if "change" in row:
        partial["med_change"] = str(row["change"]).strip() == "Ch"
    if "diabetesMed" in row:
        partial["diabetes_med"] = str(row["diabetesMed"]).strip() == "Yes"
    return normalize_features(partial)


def feature_schema() -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for key, default in FEATURE_DEFAULTS.items():
        spec: dict[str, Any] = {"key": key, "label": key.replace("_", " ").capitalize(), "required": False,
                                "default": default, "what_if_editable": key in _WHAT_IF, "help": ""}
        if key in _INT_RANGES:
            spec.update(type="int", min=_INT_RANGES[key][0], max=_INT_RANGES[key][1])
        elif key in ("med_change", "diabetes_med"):
            spec["type"] = "bool"
        elif key.startswith("diag_"):
            spec["type"] = "icd9"
        elif key == "medications":
            spec["type"] = "medications"
        else:
            spec["type"] = "category"
            choices = {"race": codes.RACES, "gender": codes.GENDERS, "age_band": codes.AGE_BANDS,
                       "max_glu_serum": codes.GLUCOSE_RESULTS, "a1c_result": codes.A1C_RESULTS,
                       "admission_type_id": tuple(codes.ADMISSION_TYPES),
                       "discharge_disposition_id": tuple(codes.DISCHARGE_DISPOSITIONS),
                       "admission_source_id": tuple(codes.ADMISSION_SOURCES)}.get(key)
            if choices:
                spec["choices"] = [{"value": value, "label": str(value)} for value in choices]
        specs.append(spec)
    return specs


# ---- predictor ---------------------------------------------------------------------------------------------

def _contributions(f: Mapping[str, Any]) -> dict[str, tuple[float, str]]:
    meds = f["medications"]
    insulin = meds.get("insulin")
    return {
        "number_inpatient": (0.38 * f["number_inpatient"] - 0.2, f"{f['number_inpatient']} in the past year"),
        "number_emergency": (0.16 * f["number_emergency"] - 0.03, f"{f['number_emergency']} in the past year"),
        "time_in_hospital": (0.03 * (f["time_in_hospital"] - 4), f"{f['time_in_hospital']} days"),
        "num_medications": (0.015 * (f["num_medications"] - 15), f"{f['num_medications']} medications"),
        "number_diagnoses": (0.04 * (f["number_diagnoses"] - 7), f"{f['number_diagnoses']} diagnoses"),
        "insulin": ((0.2 if insulin in ("Up", "Down") else 0.05 if insulin else -0.05), f"Insulin {insulin or 'not used'}"),
        "a1c_result": ((0.12 if f["a1c_result"] == ">8" else -0.02), f["a1c_result"]),
        "discharge_disposition": ((0.3 if f["discharge_disposition_id"] in (3, 5, 22) else -0.04),
                                  codes.DISCHARGE_DISPOSITIONS.get(f["discharge_disposition_id"], "Unknown")),
        "primary_diagnosis": ((0.15 if codes.diagnosis_group(f["diag_1"]) == "Circulatory" else -0.03),
                              codes.icd9_description(f["diag_1"])),
        "age_band": (0.02 * (codes.age_band_midpoint(f["age_band"]) - 65) / 10, f["age_band"]),
    }


def _probability(contributions: Mapping[str, tuple[float, str]]) -> float:
    logit = math.log(BASELINE / (1 - BASELINE)) + sum(value for value, _ in contributions.values())
    return round(1 / (1 + math.exp(-logit)), 4)


def tier_for(probability: float) -> str:
    if probability >= THRESHOLDS["critical"]:
        return "critical"
    if probability >= THRESHOLDS["high"]:
        return "high"
    return "moderate" if probability >= THRESHOLDS["moderate"] else "low"


def percentile_for(probability: float) -> float:
    return round(100 * (1 - math.exp(-9 * probability)), 1)


def predict(features: Mapping[str, Any], top_k: int = 8) -> dict[str, Any]:
    f = normalize_features(features)
    contributions = _contributions(f)
    probability = _probability(contributions)
    total = sum(abs(value) for value, _ in contributions.values()) or 1.0
    ranked = sorted(contributions.items(), key=lambda item: -abs(item[1][0]))
    drivers = [
        {"rank": index, "feature": key, "label": key.replace("_", " ").capitalize(), "value": display,
         "contribution": round(value, 4), "contribution_pct": round(100 * abs(value) / total, 1),
         "direction": "increases" if value > 0 else "decreases", "category": DRIVER_FEATURES[key],
         "modifiable": key in MODIFIABLE_DRIVER_FEATURES,
         "explanation": f"{key.replace('_', ' ').capitalize()} {'raises' if value > 0 else 'lowers'} the estimated risk."}
        for index, (key, (value, display)) in enumerate(ranked[:top_k], start=1) if abs(value) >= 0.005
    ]
    return {"probability": probability, "risk_score": round(probability * 100),
            "percentile": percentile_for(probability), "tier": tier_for(probability),
            "baseline_probability": BASELINE, "model_version": MODEL_VERSION, "drivers": drivers}


def predict_batch(features_list: list[Mapping[str, Any]], top_k: int = 8, with_drivers: bool = True) -> list[dict[str, Any]]:
    results = [predict(features, top_k) for features in features_list]
    if not with_drivers:
        for result in results:
            result["drivers"] = []
    return results


def what_if(features: Mapping[str, Any], overrides: Mapping[str, Any], top_k: int = 8) -> dict[str, Any]:
    before = normalize_features(features)
    after = normalize_features({**before, **overrides})
    baseline, scenario = predict(before, top_k), predict(after, top_k)
    delta = round(scenario["probability"] - baseline["probability"], 4)
    changes = [{"feature": key, "label": key.replace("_", " ").capitalize(), "before": str(before[key]),
                "after": str(after[key])} for key in before if before[key] != after[key]]
    return {"baseline": baseline, "scenario": scenario, "delta_probability": delta,
            "relative_change_pct": round(100 * delta / baseline["probability"], 1) if baseline["probability"] else 0.0,
            "tier_changed": baseline["tier"] != scenario["tier"], "changes": changes, "scenario_features": after}


def get_model_card() -> dict[str, Any]:
    return {
        "model_version": MODEL_VERSION, "algorithm": "Test stub (hand-written logistic formula)",
        "explanation_method": "Exact additive contributions", "trained_at": "2026-01-01T00:00:00Z",
        "dataset": {"name": "stub", "source_url": "", "n_encounters_raw": 0, "n_encounters_used": 0, "n_patients": 0,
                    "n_train": 0, "n_validation": 0, "n_test": 0, "exclusions": [], "target": "readmitted <30",
                    "positive_rate": BASELINE, "split": "none"},
        "features": feature_schema(), "thresholds": dict(THRESHOLDS), "tier_policy": "stub", "tiers": [],
        "metrics": {"roc_auc": 0.5, "pr_auc": 0.1, "brier": 0.1, "log_loss": 0.3, "prevalence": BASELINE, "n_test": 0},
        "roc_curve": [], "pr_curve": [], "calibration": [], "confusion": [], "global_importance": [], "fairness": [],
        "benchmarks": [], "score_distribution": [], "intended_use": "tests only", "limitations": ["test stub"],
    }


features = SimpleNamespace(
    FEATURE_DEFAULTS=FEATURE_DEFAULTS, FeatureValidationError=FeatureValidationError,
    normalize_features=normalize_features, raw_row_to_features=raw_row_to_features, feature_schema=feature_schema,
)
predictor = SimpleNamespace(
    ModelNotTrainedError=ModelNotTrainedError, load=lambda force=False: None, is_loaded=lambda: True,
    is_available=lambda: True, predict=predict, predict_batch=predict_batch, what_if=what_if, tier_for=tier_for,
    get_thresholds=lambda: dict(THRESHOLDS), get_model_card=get_model_card, model_version=lambda: MODEL_VERSION,
    percentile_for=percentile_for,
)
