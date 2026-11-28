"""Tests for app.ml.features (no model artifact needed)."""
from __future__ import annotations

import pytest

from app.common import codes
from app.contracts import EXAMPLE_FEATURES, PatientFeatures
from app.ml.features import (FEATURE_DEFAULTS, FeatureValidationError, feature_schema, normalize_features,
                             raw_row_to_features)

RAW_EXAMPLE = {
    "race": "Caucasian", "gender": "Female", "age": "[70-80)", "admission_type_id": "1",
    "discharge_disposition_id": "1", "admission_source_id": "7", "time_in_hospital": "7",
    "payer_code": "MC", "medical_specialty": "?", "num_lab_procedures": "58",
    "num_procedures": "1", "num_medications": "21", "number_outpatient": "0",
    "number_emergency": "2", "number_inpatient": "3", "diag_1": "428", "diag_2": "250.02",
    "diag_3": "585", "number_diagnoses": "9", "max_glu_serum": "None", "A1Cresult": ">8",
    "metformin": "Steady", "insulin": "Up", "change": "Ch", "diabetesMed": "Yes",
}


def test_raw_row_matches_contract_example():
    assert raw_row_to_features(RAW_EXAMPLE) == {**EXAMPLE_FEATURES, "medical_specialty": "Unknown"}


def test_raw_row_handles_missing_markers_and_extra_columns():
    row = {
        "encounter_id": "1", "patient_nbr": "2", "weight": "?", "readmitted": "<30",
        "race": "?", "gender": "Unknown/Invalid", "age": "74", "payer_code": "?", "diag_1": "?",
        "diag_2": float("nan"), "max_glu_serum": float("nan"), "A1Cresult": "", "insulin": "No",
        "glipizide": "Down", "change": "No", "diabetesMed": "No",
    }
    features = raw_row_to_features(row)
    assert features["race"] == "Unknown" and features["gender"] == "Unknown"
    assert features["age_band"] == "[70-80)"
    assert features["payer_code"] == "Unknown"
    assert features["diag_1"] is None and features["diag_2"] is None and features["diag_3"] is None
    assert features["max_glu_serum"] == "NotMeasured" and features["a1c_result"] == "NotMeasured"
    assert features["medications"] == {"glipizide": "Down"}
    assert features["med_change"] is False and features["diabetes_med"] is False
    assert "readmitted" not in features and set(features) == set(PatientFeatures.__annotations__)


def test_normalize_fills_defaults_and_returns_new_dict():
    features = normalize_features({})
    assert features == FEATURE_DEFAULTS
    features["medications"]["insulin"] = "Up"
    assert FEATURE_DEFAULTS["medications"] == {}


def test_normalize_coerces_and_clamps():
    features = normalize_features({
        "time_in_hospital": "40", "num_medications": 0, "number_inpatient": "2.0", "diag_1": 428.0,
        "diag_2": "v57", "medications": {"Insulin": "up", "metformin": "No"}, "med_change": "Ch",
        "diabetes_med": "yes", "admission_type_id": "3", "unknown_key": 1, "age_band": 81,
    })
    assert features["time_in_hospital"] == 14
    assert features["num_medications"] == 1
    assert features["number_inpatient"] == 2
    assert features["diag_1"] == "428" and features["diag_2"] == "V57"
    assert features["medications"] == {"insulin": "Up"}
    assert features["med_change"] is True and features["diabetes_med"] is True
    assert features["admission_type_id"] == 3
    assert features["age_band"] == "[80-90)"
    assert "unknown_key" not in features


@pytest.mark.parametrize("bad, key", [
    ({"age_band": "abc"}, "age_band"),
    ({"time_in_hospital": "many"}, "time_in_hospital"),
    ({"medications": {"aspirin": "Up"}}, "medications"),
    ({"medications": {"insulin": "Sometimes"}}, "medications"),
    ({"discharge_disposition_id": 99}, "discharge_disposition_id"),
    ({"diag_1": "heart failure"}, "diag_1"),
    ({"a1c_result": "high"}, "a1c_result"),
    ({"race": "Martian"}, "race"),
])
def test_normalize_rejects_invalid_values(bad, key):
    with pytest.raises(FeatureValidationError) as info:
        normalize_features(bad)
    assert key in info.value.errors


def test_feature_schema_covers_every_feature():
    schema = feature_schema()
    assert {item["key"] for item in schema} == set(PatientFeatures.__annotations__)
    assert len(schema) == len(PatientFeatures.__annotations__)
    by_key = {item["key"]: item for item in schema}
    editable = {key for key, item in by_key.items() if item["what_if_editable"]}
    assert editable == {
        "time_in_hospital", "num_medications", "num_lab_procedures", "num_procedures", "number_inpatient",
        "number_emergency", "number_outpatient", "number_diagnoses", "discharge_disposition_id", "a1c_result",
        "max_glu_serum", "medications", "med_change", "diabetes_med",
    }
    assert by_key["time_in_hospital"]["min"] == 1 and by_key["time_in_hospital"]["max"] == 14
    assert {c["value"] for c in by_key["discharge_disposition_id"]["choices"]} == set(codes.DISCHARGE_DISPOSITIONS)
    for item in schema:
        assert item["type"] in ("int", "category", "bool", "icd9", "medications")
        assert item["label"] and item["help"]
        assert item["default"] == FEATURE_DEFAULTS[item["key"]]
