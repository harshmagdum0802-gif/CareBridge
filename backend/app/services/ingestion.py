"""Patient intake: manual creation and CSV upload. Every new encounter is validated, scored and
given a rules-based plan DRAFT (pending clinician review when the tier is high or critical)."""
from __future__ import annotations

import csv
import io
import re
import sqlite3
import zlib
from typing import Any, Mapping

from app.common import codes
from app.config import settings
from app.contracts import LANGUAGES, RISK_TIERS
from app.services import audit, identity, ml_adapter, plans, records, scoring, users, util
from app.services.errors import ApiError, BadRequest, ValidationFailed

MAX_CSV_ROWS = 2000
_ICD9 = re.compile(r"^(?:[VE]\d{1,4}|\d{1,3})(?:\.\d{1,2})?$", re.IGNORECASE)
_MED_STATUSES = ("Steady", "Up", "Down")
#: Raw dataset column -> PatientFeatures key, for columns whose name differs.
_RAW_TO_FEATURE = {"age": "age_band", "A1Cresult": "a1c_result", "change": "med_change", "diabetesMed": "diabetes_med"}
_IDENTITY_COLUMNS = ("first_name", "last_name", "phone", "email", "preferred_language", "department")
_IGNORED_COLUMNS = ("encounter_id", "patient_nbr", "weight", "readmitted")
RAW_FEATURE_COLUMNS: tuple[str, ...] = (
    "race", "gender", "age", "admission_type_id", "discharge_disposition_id", "admission_source_id",
    "time_in_hospital", "payer_code", "medical_specialty", "num_lab_procedures", "num_procedures", "num_medications",
    "number_outpatient", "number_emergency", "number_inpatient", "diag_1", "diag_2", "diag_3", "number_diagnoses",
    "max_glu_serum", "A1Cresult", *codes.MEDICATION_NAMES, "change", "diabetesMed",
)


# ---- feature validation -----------------------------------------------------------------------------------

def validate_partial_features(partial: Mapping[str, Any], prefix: str = "features.") -> None:
    """Reject out-of-range or unknown values BEFORE normalisation (which clamps silently).
    Driven by the ML feature schema so the form, the CSV upload and the API agree."""
    schema = {spec["key"]: spec for spec in ml_adapter.feature_schema()}
    errors: dict[str, str] = {}
    for key, value in partial.items():
        spec = schema.get(key)
        if spec is None or value is None:
            continue
        field = f"{prefix}{key}"
        kind = spec.get("type")
        if kind == "int":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
                errors[field] = "must be a whole number"
            elif "min" in spec and "max" in spec and not spec["min"] <= int(value) <= spec["max"]:
                errors[field] = f"must be between {spec['min']} and {spec['max']}"
        elif kind == "category":
            allowed = [choice.get("value") for choice in spec.get("choices") or []]
            if allowed and value not in allowed and str(value) not in [str(item) for item in allowed]:
                errors[field] = "is not one of the allowed values"
        elif kind == "bool":
            if not isinstance(value, bool):
                errors[field] = "must be true or false"
        elif kind == "icd9":
            if not isinstance(value, str) or not _ICD9.match(value.strip()):
                errors[field] = "must be an ICD-9 code such as 428 or 250.02"
        elif kind == "medications":
            if not isinstance(value, dict):
                errors[field] = "must be an object of drug name to status"
            else:
                for name, status in value.items():
                    if name not in codes.MEDICATION_CLASSES:
                        errors[f"{field}.{name}"] = "is not a medication tracked by the model"
                    elif status not in (*_MED_STATUSES, "No"):
                        errors[f"{field}.{name}"] = "status must be Steady, Up or Down"
    if errors:
        raise ValidationFailed(errors)


def clean_features(partial: Mapping[str, Any], prefix: str = "features.") -> dict[str, Any]:
    validate_partial_features(partial, prefix)
    features = ml_adapter.normalize_features(dict(partial))
    if int(features["discharge_disposition_id"]) in codes.EXCLUDED_DISCHARGE_DISPOSITIONS:
        raise ValidationFailed({f"{prefix}discharge_disposition_id":
                                "death and hospice dispositions cannot be scored for readmission"})
    return features


# ---- shared insert -------------------------------------------------------------------------------------------

def _resolve_dates(status: str, los: int, admit: str | None, expected: str | None, discharge: str | None,
                   prefix: str = "") -> tuple[str, str | None, str | None]:
    today = util.today_iso()
    errors: dict[str, str] = {}

    def parse(value: str | None, field: str) -> str | None:
        if value in (None, ""):
            return None
        try:
            return util.parse_date(str(value)).isoformat()
        except ValueError:
            errors[f"{prefix}{field}"] = "must be a date (YYYY-MM-DD)"
            return None

    admit, expected, discharge = parse(admit, "admit_date"), parse(expected, "expected_discharge_date"), parse(discharge, "discharge_date")
    if status == "discharged":
        discharge = discharge or today
        admit = admit or util.add_days(discharge, -los)
        expected = expected or discharge
        if discharge > today:
            errors[f"{prefix}discharge_date"] = "cannot be in the future"
    else:
        admit = admit or util.add_days(today, -los)
        expected = expected or util.add_days(today, 1)
        discharge = None
        if expected < admit:
            errors[f"{prefix}expected_discharge_date"] = "cannot be before the admission date"
    if admit > today:
        errors[f"{prefix}admit_date"] = "cannot be in the future"
    if discharge and discharge < admit:
        errors[f"{prefix}discharge_date"] = "cannot be before the admission date"
    if errors:
        raise ValidationFailed(errors)
    return admit, expected, discharge


def _insert(
    conn: sqlite3.Connection, actor: Mapping[str, Any], *, person: Mapping[str, Any], features: Mapping[str, Any],
    department: str, status: str, dates: tuple[str, str | None, str | None], coordinator_id: int | None,
    source: str, prediction: Mapping[str, Any] | None = None,
) -> int:
    patient_id = records.insert_patient(conn, {
        **person, "gender": features["gender"], "race": features["race"], "age_band": features["age_band"],
        "source": source,
    })
    encounter_id = records.insert_encounter(
        conn, patient_id=patient_id, features=features, cohort="active", status=status, department=department,
        admit_date=dates[0], expected_discharge_date=dates[1], discharge_date=dates[2],
        coordinator_id=coordinator_id, clinician_id=users.DEPARTMENT_CLINICIAN.get(department, 1),
    )
    name = f"{person['first_name']} {person['last_name']}"
    audit.log(conn, actor, "patient.csv_imported" if source == "csv" else "patient.created", "encounter", encounter_id,
              f"{name} {'imported from CSV' if source == 'csv' else 'registered'} ({department}, {status})",
              encounter_id=encounter_id, patient_id=patient_id,
              details={"source": source, "department": department, "status": status})
    if prediction is None:
        prediction = ml_adapter.predict(features, top_k=settings.top_k_drivers)
    scoring.persist_assessment(conn, encounter_id, prediction, features, "ingest", actor)
    plans.generate_rules_plan(conn, actor, encounter_id)
    return encounter_id


def _key(*parts: Any) -> int:
    return zlib.crc32("|".join(str(part) for part in parts).encode("utf-8"))


# ---- manual create ----------------------------------------------------------------------------------------------

def create_patient(conn: sqlite3.Connection, actor: Mapping[str, Any], data: Mapping[str, Any]) -> int:
    """PatientCreate -> new patient + encounter, scored, with a rules plan draft. Returns the encounter id."""
    errors: dict[str, str] = {}
    age = data.get("age")
    if not isinstance(age, int) or isinstance(age, bool) or not 0 <= age <= 120:
        errors["age"] = "must be a whole number between 0 and 120"
    gender = str(data.get("gender") or "").strip().capitalize()
    if gender not in codes.GENDERS:
        errors["gender"] = f"must be one of {', '.join(codes.GENDERS)}"
    race = data.get("race") or (data.get("features") or {}).get("race") or "Unknown"
    if race not in codes.RACES:
        errors["race"] = f"must be one of {', '.join(codes.RACES)}"
    language = data.get("preferred_language")
    if language is not None and language not in LANGUAGES:
        errors["preferred_language"] = f"must be one of {', '.join(LANGUAGES)}"
    status = data.get("status") or "inpatient"
    if status not in ("inpatient", "discharged"):
        errors["status"] = "must be inpatient or discharged"
    department = data.get("department")
    if department is not None and department not in codes.DEPARTMENTS:
        errors["department"] = "is not a known department"
    coordinator_id = data.get("coordinator_id")
    if coordinator_id is not None:
        coordinator = users.directory(conn).get(coordinator_id)
        if coordinator is None or coordinator["role"] != "coordinator":
            errors["coordinator_id"] = "must be the id of a care coordinator"
    if errors:
        raise ValidationFailed(errors)

    partial = dict(data.get("features") or {})
    partial.update(gender=gender, race=race, age_band=codes.age_band_for(int(age)))
    features = clean_features(partial)
    dates = _resolve_dates(status, int(features["time_in_hospital"]), data.get("admit_date"),
                           data.get("expected_discharge_date"), data.get("discharge_date"))
    synthetic = identity.synthesize(_key(data.get("first_name"), data.get("last_name"), age, util.now_iso()),
                                    gender, features["age_band"], race)
    person = {
        "first_name": (data.get("first_name") or synthetic["first_name"]).strip(),
        "last_name": (data.get("last_name") or synthetic["last_name"]).strip(),
        "age": int(age), "preferred_language": language or "en",
        "phone": data.get("phone") or synthetic["phone"], "email": data.get("email") or synthetic["email"],
        "lives_alone": bool(data.get("lives_alone", False)), "has_caregiver": bool(data.get("has_caregiver", True)),
        "transport_barrier": bool(data.get("transport_barrier", False)),
    }
    department = department or codes.derive_department(features["medical_specialty"], features["diag_1"])
    return _insert(conn, actor, person=person, features=features, department=department, status=status,
                   dates=dates, coordinator_id=coordinator_id, source="manual")


# ---- CSV upload ---------------------------------------------------------------------------------------------------

def csv_template() -> str:
    """Header plus three example rows in the raw UCI column format (with the optional identity columns)."""
    header = [*_IDENTITY_COLUMNS, *RAW_FEATURE_COLUMNS]
    examples: list[dict[str, Any]] = [
        {"first_name": "Asha", "last_name": "Kulkarni", "phone": "+91 98200 10421", "email": "asha.kulkarni@example.org",
         "preferred_language": "mr", "department": "", "race": "Asian", "gender": "Female", "age": "[70-80)",
         "admission_type_id": 1, "discharge_disposition_id": 1, "admission_source_id": 7, "time_in_hospital": 7,
         "payer_code": "MC", "medical_specialty": "?", "num_lab_procedures": 58, "num_procedures": 1,
         "num_medications": 21, "number_outpatient": 0, "number_emergency": 2, "number_inpatient": 3,
         "diag_1": "428", "diag_2": "250.02", "diag_3": "585", "number_diagnoses": 9, "max_glu_serum": "None",
         "A1Cresult": ">8", "metformin": "Steady", "insulin": "Up", "change": "Ch", "diabetesMed": "Yes"},
        {"first_name": "", "last_name": "", "phone": "", "email": "", "preferred_language": "hi", "department": "",
         "race": "Caucasian", "gender": "Male", "age": 58, "admission_type_id": 3, "discharge_disposition_id": 1,
         "admission_source_id": 1, "time_in_hospital": 2, "payer_code": "BC", "medical_specialty": "Orthopedics",
         "num_lab_procedures": 31, "num_procedures": 2, "num_medications": 9, "number_outpatient": 1,
         "number_emergency": 0, "number_inpatient": 0, "diag_1": "715", "diag_2": "250", "diag_3": "401",
         "number_diagnoses": 5, "max_glu_serum": "None", "A1Cresult": "Norm", "metformin": "Steady", "insulin": "No",
         "change": "No", "diabetesMed": "Yes"},
        {"first_name": "Carlos", "last_name": "Ramirez", "phone": "", "email": "", "preferred_language": "es",
         "department": "Pulmonology", "race": "Hispanic", "gender": "Male", "age": "[60-70)", "admission_type_id": 1,
         "discharge_disposition_id": 6, "admission_source_id": 7, "time_in_hospital": 5, "payer_code": "MD",
         "medical_specialty": "InternalMedicine", "num_lab_procedures": 47, "num_procedures": 0,
         "num_medications": 16, "number_outpatient": 0, "number_emergency": 1, "number_inpatient": 1,
         "diag_1": "491", "diag_2": "428", "diag_3": "250.6", "number_diagnoses": 8, "max_glu_serum": ">200",
         "A1Cresult": "None", "glipizide": "Steady", "insulin": "Steady", "change": "No", "diabetesMed": "Yes"},
    ]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=header, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    for example in examples:
        writer.writerow({column: example.get(column, "No" if column in codes.MEDICATION_CLASSES else "") for column in header})
    return buffer.getvalue()


def _validate_raw_row(row: Mapping[str, str]) -> None:
    """Range and type checks on the raw values (normalisation would otherwise clamp them silently)."""
    schema = {spec["key"]: spec for spec in ml_adapter.feature_schema()}
    errors: list[str] = []
    for column, raw in row.items():
        if column is None or raw is None:
            continue
        value = str(raw).strip()
        key = _RAW_TO_FEATURE.get(column, column)
        spec = schema.get(key)
        if spec is None or value in ("", "?"):
            continue
        if spec.get("type") == "int":
            try:
                number = int(float(value))
            except ValueError:
                errors.append(f"{column}: '{value}' is not a number")
                continue
            if "min" in spec and "max" in spec and not spec["min"] <= number <= spec["max"]:
                errors.append(f"{column}: {number} is outside {spec['min']}..{spec['max']}")
    for column in codes.MEDICATION_NAMES:
        value = str(row.get(column) or "").strip()
        if value and value not in codes.MED_STATUSES:
            errors.append(f"{column}: '{value}' must be No, Steady, Up or Down")
    if errors:
        raise ValidationFailed({"row": "; ".join(errors)})


def _row_message(exc: ApiError) -> str:
    fields = (exc.details or {}).get("fields") if exc.details else None
    if isinstance(fields, dict) and fields:
        return "; ".join(message if key == "row" else f"{key.removeprefix('features.')}: {message}"
                         for key, message in fields.items())
    return exc.message


def upload_csv(conn: sqlite3.Connection, actor: Mapping[str, Any], filename: str, payload: bytes,
               status: str = "inpatient") -> dict[str, Any]:
    if status not in ("inpatient", "discharged"):
        raise BadRequest("status must be inpatient or discharged")
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BadRequest("The file is not UTF-8 text") from exc
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise BadRequest("The CSV file is empty or has no header row")
    header = [name.strip() for name in reader.fieldnames if name]
    if not set(header) & set(RAW_FEATURE_COLUMNS):
        raise BadRequest("The header row contains none of the expected dataset columns "
                         "(for example time_in_hospital, number_inpatient, diag_1). Download the template.")
    rows = list(reader)
    if len(rows) > MAX_CSV_ROWS:
        raise BadRequest(f"The file has {len(rows)} data rows; the maximum is {MAX_CSV_ROWS}")
    if not rows:
        raise BadRequest("The CSV file has a header but no data rows")

    errors: list[dict[str, Any]] = []
    prepared: list[dict[str, Any]] = []
    for number, raw in enumerate(rows, start=1):
        row = {str(key).strip(): (value.strip() if isinstance(value, str) else value)
               for key, value in raw.items() if key is not None}
        try:
            if None in raw:
                raise ValidationFailed({"row": "more values than header columns"})
            _validate_raw_row(row)
            features = ml_adapter.raw_row_to_features({key: row[key] for key in row if key in RAW_FEATURE_COLUMNS
                                                       and row[key] not in (None, "")})
            if int(features["discharge_disposition_id"]) in codes.EXCLUDED_DISCHARGE_DISPOSITIONS:
                raise ValidationFailed({"row": "death and hospice dispositions cannot be scored for readmission"})
            language = row.get("preferred_language") or None
            if language and language not in LANGUAGES:
                raise ValidationFailed({"row": f"preferred_language: '{language}' must be one of {', '.join(LANGUAGES)}"})
            department = row.get("department") or None
            if department and department not in codes.DEPARTMENTS:
                raise ValidationFailed({"row": f"department: '{department}' is not a known department"})
            synthetic = identity.synthesize(_key(filename, number, row.get("patient_nbr"), row.get("encounter_id")),
                                            features["gender"], features["age_band"], features["race"])
            age_text = str(row.get("age") or "")
            age = int(float(age_text)) if re.fullmatch(r"\d+(\.\d+)?", age_text) else synthetic["age"]
            prepared.append({
                "row": number, "features": features,
                "department": department or codes.derive_department(features["medical_specialty"], features["diag_1"]),
                "person": {
                    "first_name": row.get("first_name") or synthetic["first_name"],
                    "last_name": row.get("last_name") or synthetic["last_name"], "age": age,
                    "preferred_language": language or synthetic["preferred_language"],
                    "phone": row.get("phone") or synthetic["phone"], "email": row.get("email") or synthetic["email"],
                    "lives_alone": synthetic["lives_alone"], "has_caregiver": synthetic["has_caregiver"],
                    "transport_barrier": synthetic["transport_barrier"],
                },
            })
        except ApiError as exc:
            if exc.status >= 500:
                raise
            errors.append({"row": number, "message": _row_message(exc)})

    predictions = ml_adapter.predict_batch([item["features"] for item in prepared], top_k=settings.top_k_drivers)
    encounter_ids: list[int] = []
    tier_counts = {tier: 0 for tier in RISK_TIERS}
    for item, prediction in zip(prepared, predictions):
        conn.execute("SAVEPOINT csv_row")
        try:
            dates = _resolve_dates(status, int(item["features"]["time_in_hospital"]), None, None, None)
            encounter_id = _insert(conn, actor, person=item["person"], features=item["features"],
                                   department=item["department"], status=status, dates=dates, coordinator_id=None,
                                   source="csv", prediction=prediction)
            conn.execute("RELEASE SAVEPOINT csv_row")
            encounter_ids.append(encounter_id)
            tier_counts[prediction["tier"]] += 1
        except ApiError as exc:
            conn.execute("ROLLBACK TO SAVEPOINT csv_row")
            conn.execute("RELEASE SAVEPOINT csv_row")
            if exc.status >= 500:
                raise
            errors.append({"row": item["row"], "message": _row_message(exc)})
    errors.sort(key=lambda error: error["row"])
    return {
        "filename": filename, "rows_received": len(rows), "created": len(encounter_ids), "failed": len(errors),
        "errors": errors, "encounter_ids": encounter_ids, "tier_counts": tier_counts,
        "preview": records.list_items_by_ids(conn, encounter_ids[:50]),
    }
