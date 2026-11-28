"""Canonical patient features: defaults, raw-row conversion, validation and the form schema.

Public interface (docs/INTERNAL_INTERFACES.md section 1.2):
    FEATURE_DEFAULTS, FeatureValidationError, raw_row_to_features, normalize_features, feature_schema

Pure Python, no pandas / numpy import, so it is cheap to import and fast per row.
"""
from __future__ import annotations

import math
import re
from typing import Any, Final, Mapping

from app.common import codes
from app.contracts import FeatureSpec, PatientFeatures

__all__ = [
    "FEATURE_DEFAULTS",
    "FeatureValidationError",
    "INT_RANGES",
    "WHAT_IF_EDITABLE",
    "feature_schema",
    "normalize_features",
    "raw_row_to_features",
]


class FeatureValidationError(ValueError):
    """Raised by normalize_features. `.errors` maps feature key -> message."""

    errors: dict[str, str]

    def __init__(self, errors: dict[str, str]):
        self.errors = dict(errors)
        detail = "; ".join(f"{key}: {message}" for key, message in self.errors.items())
        super().__init__(f"Invalid patient features: {detail}")


FEATURE_DEFAULTS: Final[PatientFeatures] = {
    "race": "Unknown",
    "gender": "Unknown",
    "age_band": "[60-70)",
    "admission_type_id": 1,
    "discharge_disposition_id": 1,
    "admission_source_id": 7,
    "time_in_hospital": 3,
    "payer_code": "Unknown",
    "medical_specialty": "Unknown",
    "num_lab_procedures": 43,
    "num_procedures": 1,
    "num_medications": 15,
    "number_outpatient": 0,
    "number_emergency": 0,
    "number_inpatient": 0,
    "diag_1": None,
    "diag_2": None,
    "diag_3": None,
    "number_diagnoses": 7,
    "max_glu_serum": "NotMeasured",
    "a1c_result": "NotMeasured",
    "medications": {},
    "med_change": False,
    "diabetes_med": False,
}

#: Inclusive clamp ranges of the integer features (observed ranges of the UCI dataset).
INT_RANGES: Final[dict[str, tuple[int, int]]] = {
    "time_in_hospital": (1, 14),
    "num_lab_procedures": (0, 132),
    "num_procedures": (0, 6),
    "num_medications": (1, 81),
    "number_outpatient": (0, 42),
    "number_emergency": (0, 76),
    "number_inpatient": (0, 21),
    "number_diagnoses": (1, 16),
}

WHAT_IF_EDITABLE: Final[frozenset[str]] = frozenset({
    "time_in_hospital", "num_medications", "num_lab_procedures", "num_procedures",
    "number_inpatient", "number_emergency", "number_outpatient", "number_diagnoses",
    "discharge_disposition_id", "a1c_result", "max_glu_serum", "medications",
    "med_change", "diabetes_med",
})

_ID_TABLES: Final[dict[str, dict[int, str]]] = {
    "admission_type_id": codes.ADMISSION_TYPES,
    "discharge_disposition_id": codes.DISCHARGE_DISPOSITIONS,
    "admission_source_id": codes.ADMISSION_SOURCES,
}

_MISSING_TEXT: Final[frozenset[str]] = frozenset({"", "?", "nan", "null", "n/a", "na"})
_ICD9_PATTERN: Final[re.Pattern[str]] = re.compile(r"^(?:[VE]\d{1,4}|\d{1,3})(?:\.\d{1,2})?$")
_AGE_BAND_PATTERN: Final[re.Pattern[str]] = re.compile(r"^\[?\s*(\d{1,3})\s*-\s*(\d{1,3})\s*\)?$")

_RACE_LOOKUP: Final[dict[str, str]] = {
    **{race.lower(): race for race in codes.RACES},
    "african american": "AfricanAmerican",
    "african-american": "AfricanAmerican",
    "black": "AfricanAmerican",
    "white": "Caucasian",
}
_GENDER_LOOKUP: Final[dict[str, str]] = {
    "female": "Female", "f": "Female", "male": "Male", "m": "Male",
    "unknown": "Unknown", "unknown/invalid": "Unknown", "other": "Unknown",
}
_PAYER_LOOKUP: Final[dict[str, str]] = {key.lower(): key for key in codes.PAYER_CODES}
_GLUCOSE_LOOKUP: Final[dict[str, str]] = {
    **{value.lower(): value for value in codes.GLUCOSE_RESULTS},
    "none": "NotMeasured", "not measured": "NotMeasured", "normal": "Norm",
}
_A1C_LOOKUP: Final[dict[str, str]] = {
    **{value.lower(): value for value in codes.A1C_RESULTS},
    "none": "NotMeasured", "not measured": "NotMeasured", "normal": "Norm",
}
_MED_LOOKUP: Final[dict[str, str]] = {name.lower(): name for name in codes.MEDICATION_NAMES}
_STATUS_LOOKUP: Final[dict[str, str]] = {status.lower(): status for status in codes.MED_STATUSES}
_TRUE_TEXT: Final[frozenset[str]] = frozenset({"1", "true", "yes", "y", "ch", "on", "t"})
_FALSE_TEXT: Final[frozenset[str]] = frozenset({"0", "false", "no", "n", "off", "f", "none"})


# --------------------------------------------------------------------------------------
# Coercion helpers
# --------------------------------------------------------------------------------------

def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    if isinstance(value, str) and value.strip().lower() in _MISSING_TEXT:
        return True
    return False


def _to_int(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    number = float(str(value).strip())
    if not math.isfinite(number):
        raise ValueError("not a finite number")
    return int(round(number))


def _clean_diag(value: Any) -> str | None:
    """Normalise an ICD-9 code. Returns None when missing, raises ValueError when malformed."""
    if _is_missing(value):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        text = str(int(number)) if number == int(number) else repr(number)
    else:
        text = str(value).strip().upper()
    if text in ("NONE", "UNKNOWN"):
        return None
    if not _ICD9_PATTERN.match(text):
        raise ValueError(f"'{value}' is not an ICD-9 code (examples: 428, 250.02, V57)")
    return text


def _clean_age_band(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(float(value)) or not 0 <= float(value) <= 120:
            raise ValueError("age must be between 0 and 120")
        return codes.age_band_for(int(value))
    text = str(value).strip()
    if text in codes.AGE_BANDS:
        return text
    match = _AGE_BAND_PATTERN.match(text)
    if match:
        low, high = int(match.group(1)), int(match.group(2))
        band = f"[{low}-{high})"
        if band in codes.AGE_BANDS:
            return band
        raise ValueError(f"'{value}' is not a 10-year age band such as [70-80)")
    try:
        age = float(text)
    except ValueError:
        raise ValueError(f"'{value}' is not an age band such as [70-80) or an age in years") from None
    if not math.isfinite(age) or not 0 <= age <= 120:
        raise ValueError("age must be between 0 and 120")
    return codes.age_band_for(int(age))


def _clean_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value in (0, 1):
            return bool(value)
        raise ValueError("expected true or false")
    text = str(value).strip().lower()
    if text in _TRUE_TEXT:
        return True
    if text in _FALSE_TEXT:
        return False
    raise ValueError(f"'{value}' is not a yes/no value")


def _clean_lookup(value: Any, lookup: Mapping[str, str], what: str) -> str:
    text = str(value).strip()
    found = lookup.get(text.lower())
    if found is None:
        raise ValueError(f"'{value}' is not a valid {what}")
    return found


def _clean_medications(value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise ValueError("expected an object mapping drug name to Steady, Up or Down")
    cleaned: dict[str, str] = {}
    for raw_name, raw_status in value.items():
        name = _MED_LOOKUP.get(str(raw_name).strip().lower())
        if name is None:
            raise ValueError(f"unknown medication '{raw_name}'")
        if _is_missing(raw_status):
            continue
        status = _STATUS_LOOKUP.get(str(raw_status).strip().lower())
        if status is None:
            raise ValueError(f"medication '{name}' has invalid status '{raw_status}' (use Steady, Up, Down or No)")
        if status != "No":
            cleaned[name] = status
    # Stable order: dataset column order.
    return {name: cleaned[name] for name in codes.MEDICATION_NAMES if name in cleaned}


# --------------------------------------------------------------------------------------
# Public functions
# --------------------------------------------------------------------------------------

def normalize_features(partial: Mapping[str, Any]) -> PatientFeatures:
    """Fill defaults, coerce types, clamp numeric ranges, validate categories and medication
    names / statuses. Unknown keys are ignored. Returns a NEW complete dict.
    Raises FeatureValidationError for values that cannot be coerced."""
    if not isinstance(partial, Mapping):
        raise FeatureValidationError({"features": "expected an object"})
    errors: dict[str, str] = {}
    out: dict[str, Any] = {}

    def take(key: str, cleaner: Any) -> None:
        value = partial.get(key)
        if _is_missing(value):
            default = FEATURE_DEFAULTS[key]  # type: ignore[literal-required]
            out[key] = dict(default) if isinstance(default, dict) else default
            return
        try:
            out[key] = cleaner(value)
        except (ValueError, TypeError) as exc:
            errors[key] = str(exc) or "invalid value"

    take("race", lambda v: _clean_lookup(v, _RACE_LOOKUP, "race"))
    take("gender", lambda v: _clean_lookup(v, _GENDER_LOOKUP, "gender"))
    take("age_band", _clean_age_band)

    for key, table in _ID_TABLES.items():
        def clean_id(value: Any, _table: dict[int, str] = table, _key: str = key) -> int:
            try:
                number = _to_int(value)
            except (ValueError, TypeError):
                raise ValueError(f"'{value}' is not a whole number") from None
            if number not in _table:
                raise ValueError(f"{number} is not a known {_key} code")
            return number
        take(key, clean_id)

    for key, (low, high) in INT_RANGES.items():
        def clean_int(value: Any, _low: int = low, _high: int = high) -> int:
            try:
                number = _to_int(value)
            except (ValueError, TypeError):
                raise ValueError(f"'{value}' is not a whole number") from None
            return max(_low, min(_high, number))
        take(key, clean_int)

    take("payer_code", lambda v: _clean_lookup(v, _PAYER_LOOKUP, "payer code"))
    take("medical_specialty", lambda v: str(v).strip()[:80])
    for key in ("diag_1", "diag_2", "diag_3"):
        take(key, _clean_diag)
    take("max_glu_serum", lambda v: _clean_lookup(v, _GLUCOSE_LOOKUP, "glucose serum result"))
    take("a1c_result", lambda v: _clean_lookup(v, _A1C_LOOKUP, "A1C result"))
    take("med_change", _clean_bool)
    take("diabetes_med", _clean_bool)

    meds_value = partial.get("medications")
    if meds_value is None:
        out["medications"] = {}
    else:
        try:
            out["medications"] = _clean_medications(meds_value)
        except (ValueError, TypeError) as exc:
            errors["medications"] = str(exc) or "invalid value"

    if errors:
        raise FeatureValidationError(errors)
    # Return keys in the canonical PatientFeatures order.
    return {key: out[key] for key in FEATURE_DEFAULTS}  # type: ignore[return-value]


def raw_row_to_features(row: Mapping[str, Any]) -> PatientFeatures:
    """Convert one row with RAW DATASET column names (diabetic_data.csv / holdout.csv / an
    uploaded CSV, values possibly all strings) into canonical features.

    "?" -> "Unknown" / None, `age` band string or plain number, `A1Cresult` -> a1c_result,
    "None"/NaN/"" lab values -> "NotMeasured", the 23 drug columns -> `medications`
    (non-"No" only), `change` "Ch" -> med_change True, `diabetesMed` "Yes" -> diabetes_med True,
    numeric strings -> int. Missing columns take FEATURE_DEFAULTS. Ends with normalize_features.
    """
    partial: dict[str, Any] = {}

    for key in ("race", "gender", "admission_type_id", "discharge_disposition_id", "admission_source_id",
                "payer_code", "medical_specialty", "diag_1", "diag_2", "diag_3", "max_glu_serum",
                *INT_RANGES):
        if key in row:
            partial[key] = row[key]

    # Age: raw column `age` (band or number); the canonical key is accepted as well.
    if "age" in row and not _is_missing(row["age"]):
        partial["age_band"] = row["age"]
    elif "age_band" in row:
        partial["age_band"] = row["age_band"]

    if "A1Cresult" in row:
        partial["a1c_result"] = row["A1Cresult"]
    elif "a1c_result" in row:
        partial["a1c_result"] = row["a1c_result"]

    medications: dict[str, Any] = {}
    for name in codes.MEDICATION_NAMES:
        value = row.get(name)
        if _is_missing(value):
            continue
        medications[name] = value
    nested = row.get("medications")
    if isinstance(nested, Mapping):
        medications.update(nested)
    partial["medications"] = medications

    change = row.get("change", row.get("med_change"))
    if not _is_missing(change):
        partial["med_change"] = change
    diabetes_med = row.get("diabetesMed", row.get("diabetes_med"))
    if not _is_missing(diabetes_med):
        partial["diabetes_med"] = diabetes_med

    return normalize_features(partial)


def _choices(table: Mapping[Any, str]) -> list[dict[str, Any]]:
    return [{"value": value, "label": label} for value, label in table.items()]


def _plain_choices(values: tuple[str, ...], labels: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    return [{"value": value, "label": (labels or {}).get(value, value)} for value in values]


def feature_schema() -> list[FeatureSpec]:
    """One FeatureSpec per PatientFeatures key, in form order."""
    lab_labels_glu = {"NotMeasured": "Not measured", "Norm": "Normal", ">200": "Above 200 mg/dL", ">300": "Above 300 mg/dL"}
    lab_labels_a1c = {"NotMeasured": "Not measured", "Norm": "Normal", ">7": "Above 7%", ">8": "Above 8%"}
    age_labels = {band: f"{band.strip('[)').split('-')[0]}-{int(band.strip('[)').split('-')[1]) - 1} years"
                  for band in codes.AGE_BANDS}
    race_labels = {"AfricanAmerican": "African American"}

    def spec(key: str, label: str, type_: str, help_: str, *, required: bool = False,
             choices: list[dict[str, Any]] | None = None) -> FeatureSpec:
        default = FEATURE_DEFAULTS[key]  # type: ignore[literal-required]
        item: dict[str, Any] = {
            "key": key, "label": label, "type": type_, "required": required,
            "default": dict(default) if isinstance(default, dict) else default,
        }
        if key in INT_RANGES:
            item["min"], item["max"] = INT_RANGES[key]
        if choices is not None:
            item["choices"] = choices
        item["what_if_editable"] = key in WHAT_IF_EDITABLE
        item["help"] = help_
        return item  # type: ignore[return-value]

    medication_choices = [
        {"value": name, "label": f"{name} ({codes.MEDICATION_CLASSES[name]})"} for name in codes.MEDICATION_NAMES
    ]
    return [
        spec("age_band", "Age band", "category", "Ten-year age band of the patient.", required=True,
             choices=_plain_choices(codes.AGE_BANDS, age_labels)),
        spec("gender", "Gender", "category", "Recorded gender.", required=True,
             choices=_plain_choices(codes.GENDERS)),
        spec("race", "Race", "category", "Recorded race; used for fairness monitoring as well as scoring.",
             choices=_plain_choices(codes.RACES, race_labels)),
        spec("payer_code", "Insurance / payer", "category", "Primary payer for this stay.",
             choices=_choices(codes.PAYER_CODES)),
        spec("admission_type_id", "Admission type", "category", "How the patient was admitted.",
             choices=_choices(codes.ADMISSION_TYPES)),
        spec("admission_source_id", "Admission source", "category", "Where the patient was admitted from.",
             choices=_choices(codes.ADMISSION_SOURCES)),
        spec("medical_specialty", "Admitting specialty", "category",
             "Specialty of the admitting physician as written in the source data; leave Unknown if not recorded."),
        spec("time_in_hospital", "Length of stay (days)", "int", "Days between admission and discharge, 1 to 14.",
             required=True),
        spec("discharge_disposition_id", "Discharge destination", "category",
             "Where the patient goes after discharge (planned destination while still inpatient).",
             choices=_choices(codes.DISCHARGE_DISPOSITIONS)),
        spec("diag_1", "Primary diagnosis (ICD-9)", "icd9", "Primary ICD-9 code, for example 428 or 250.02.",
             required=True),
        spec("diag_2", "Secondary diagnosis (ICD-9)", "icd9", "First secondary ICD-9 code, optional."),
        spec("diag_3", "Additional diagnosis (ICD-9)", "icd9", "Second secondary ICD-9 code, optional."),
        spec("number_diagnoses", "Number of diagnoses recorded", "int",
             "Total number of diagnoses entered for the stay."),
        spec("number_inpatient", "Prior inpatient admissions (last year)", "int",
             "Hospital admissions in the 12 months before this stay.", required=True),
        spec("number_emergency", "Prior emergency visits (last year)", "int",
             "Emergency department visits in the 12 months before this stay."),
        spec("number_outpatient", "Prior outpatient visits (last year)", "int",
             "Outpatient visits in the 12 months before this stay."),
        spec("num_lab_procedures", "Lab tests during stay", "int", "Number of lab tests performed during the stay."),
        spec("num_procedures", "Procedures during stay", "int",
             "Number of non-lab procedures performed during the stay."),
        spec("num_medications", "Distinct medications during stay", "int",
             "Number of distinct medications administered during the stay; 15 or more counts as polypharmacy.",
             required=True),
        spec("a1c_result", "HbA1c result", "category", "HbA1c test result during the stay, if measured.",
             choices=_plain_choices(codes.A1C_RESULTS, lab_labels_a1c)),
        spec("max_glu_serum", "Glucose serum test", "category",
             "Maximum glucose serum test result during the stay, if measured.",
             choices=_plain_choices(codes.GLUCOSE_RESULTS, lab_labels_glu)),
        spec("medications", "Diabetes medications", "medications",
             "Active diabetes medications with their status: Steady (continued), Up (dose increased) "
             "or Down (dose decreased).", choices=medication_choices),
        spec("med_change", "Diabetes medication changed during stay", "bool",
             "True if any diabetes medication was started, stopped or had its dose changed."),
        spec("diabetes_med", "Diabetes medication prescribed", "bool",
             "True if any diabetes medication was prescribed during the stay."),
    ]
