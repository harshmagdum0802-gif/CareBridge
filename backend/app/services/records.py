"""Patient and encounter rows: inserts, lookups and the REST serialisers shared by every service."""
from __future__ import annotations

import sqlite3
import uuid
from typing import Any, Mapping

from app.common import codes
from app.config import settings
from app.services import users, util
from app.services.errors import NotFound

CHANGE_TEXT = {"Up": "dose increased", "Down": "dose decreased", "Steady": "continued, no change"}

#: Encounters that belong on the worklist: inpatients, and discharged patients inside the
#: follow-up window whose outcome is still unknown. Bind one parameter: the window start date.
WORKLIST_SCOPE = (
    "e.cohort = 'active' AND (e.status = 'inpatient' OR (e.outcome = 'unknown' AND e.discharge_date >= ?))"
)

#: Columns for list views (encounter joined with patient).
LIST_SELECT = (
    "SELECT e.id AS encounter_id, e.patient_id, e.cohort, e.status, e.department, e.admit_date,"
    " e.expected_discharge_date, e.discharge_date, e.time_in_hospital, e.primary_diagnosis, e.diag_1, e.outcome,"
    " e.coordinator_id, e.clinician_id, e.current_assessment_id, e.risk_probability, e.risk_score,"
    " e.risk_percentile, e.risk_tier, e.effective_tier, e.risk_review_status, e.created_at AS encounter_created_at,"
    " p.mrn, p.first_name, p.last_name, p.age, p.gender, p.phone"
    " FROM encounters e JOIN patients p ON p.id = e.patient_id"
)


def window_start() -> str:
    """Earliest discharge date still inside the 30-day follow-up window."""
    return util.add_days(util.today(), -settings.followup_window_days)


def full_name(row: Mapping[str, Any]) -> str:
    return f"{row['first_name']} {row['last_name']}".strip()


# ---- lookups ---------------------------------------------------------------------------

def get_patient_row(conn: sqlite3.Connection, patient_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if row is None:
        raise NotFound(f"Patient {patient_id} not found")
    return row


def get_encounter_row(conn: sqlite3.Connection, encounter_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM encounters WHERE id = ?", (encounter_id,)).fetchone()
    if row is None:
        raise NotFound(f"Encounter {encounter_id} not found")
    return row


def require_active(encounter: Mapping[str, Any], action: str) -> None:
    """Historical encounters are closed records used for analytics: nothing new is drafted for them."""
    if encounter["cohort"] != "active":
        from app.services.errors import Conflict

        raise Conflict(f"This is a closed historical encounter; cannot {action}")


def features_of(encounter: Mapping[str, Any]) -> dict[str, Any]:
    return util.loads(encounter["features_json"], {})


# ---- derived clinical views ----------------------------------------------------------------

def diagnoses(features: Mapping[str, Any]) -> list[dict[str, Any]]:
    result = []
    for position, key in enumerate(("diag_1", "diag_2", "diag_3"), start=1):
        code = features.get(key)
        if code:
            result.append({"position": position, "code": str(code), "description": codes.icd9_description(code),
                           "group": codes.diagnosis_group(code)})
    return result


def medications(features: Mapping[str, Any]) -> list[dict[str, Any]]:
    meds = features.get("medications") or {}
    names = sorted(meds, key=lambda name: (name != "insulin", name))
    return [
        {"name": name, "drug_class": codes.MEDICATION_CLASSES.get(name, "Other"), "status": meds[name],
         "change_text": CHANGE_TEXT.get(meds[name], "continued, no change")}
        for name in names if meds[name] in CHANGE_TEXT
    ]


def flags(patient: Mapping[str, Any], features: Mapping[str, Any]) -> dict[str, bool]:
    """Context flags, exactly as defined in docs/INTERNAL_INTERFACES.md section 3.4."""
    disposition = int(features.get("discharge_disposition_id") or 0)
    return {
        "lives_alone": bool(patient["lives_alone"]),
        "no_caregiver": not bool(patient["has_caregiver"]),
        "transport_barrier": bool(patient["transport_barrier"]),
        "non_english_speaker": patient["preferred_language"] != "en",
        "polypharmacy": int(features.get("num_medications") or 0) >= 15,
        "ama_discharge": disposition == 7,
        "elderly": int(patient["age"]) >= 75,
        "frequent_admissions": int(features.get("number_inpatient") or 0) >= 2,
        "frequent_ed": int(features.get("number_emergency") or 0) >= 2,
        "on_insulin": "insulin" in (features.get("medications") or {}),
        "poor_glycemic_control": features.get("a1c_result") == ">8" or features.get("max_glu_serum") == ">300",
        "long_stay": int(features.get("time_in_hospital") or 0) >= 7,
        "discharged_home": disposition in codes.HOME_DISPOSITIONS,
    }


# ---- serialisers ----------------------------------------------------------------------------

def patient_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"], "mrn": row["mrn"], "first_name": row["first_name"], "last_name": row["last_name"],
        "name": full_name(row), "age": row["age"], "age_band": row["age_band"], "gender": row["gender"],
        "race": row["race"], "preferred_language": row["preferred_language"], "phone": row["phone"],
        "email": row["email"], "lives_alone": bool(row["lives_alone"]), "has_caregiver": bool(row["has_caregiver"]),
        "transport_barrier": bool(row["transport_barrier"]), "source": row["source"], "created_at": row["created_at"],
    }


def followup_window_ends(discharge_date: str | None) -> str | None:
    return util.add_days(discharge_date, settings.followup_window_days) if discharge_date else None


def days_since_discharge(discharge_date: str | None) -> int | None:
    return util.days_between(discharge_date, util.today()) if discharge_date else None


def encounter_dict(conn: sqlite3.Connection, row: Mapping[str, Any]) -> dict[str, Any]:
    features = features_of(row)
    return {
        "id": row["id"], "patient_id": row["patient_id"], "cohort": row["cohort"], "status": row["status"],
        "department": row["department"], "admit_date": row["admit_date"],
        "expected_discharge_date": row["expected_discharge_date"], "discharge_date": row["discharge_date"],
        "length_of_stay": row["time_in_hospital"],
        "followup_window_ends": followup_window_ends(row["discharge_date"]),
        "days_since_discharge": days_since_discharge(row["discharge_date"]),
        "admission_type": codes.ADMISSION_TYPES.get(int(features.get("admission_type_id") or 0), "Not available"),
        "admission_source": codes.ADMISSION_SOURCES.get(int(features.get("admission_source_id") or 0), "Not available"),
        "discharge_disposition": codes.DISCHARGE_DISPOSITIONS.get(int(row["discharge_disposition_id"] or 0), "Not available"),
        "payer": codes.PAYER_CODES.get(str(features.get("payer_code")), "Unknown"),
        "medical_specialty": str(features.get("medical_specialty") or "Unknown"),
        "outcome": row["outcome"], "outcome_source": row["outcome_source"], "readmitted_at": row["readmitted_at"],
        "coordinator": users.ref(conn, row["coordinator_id"]), "clinician": users.ref(conn, row["clinician_id"]),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def risk_brief(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """RiskBrief from the denormalised risk columns of an encounter row."""
    if row["current_assessment_id"] is None or row["risk_probability"] is None:
        return None
    return {
        "assessment_id": row["current_assessment_id"], "probability": row["risk_probability"],
        "risk_score": row["risk_score"], "percentile": row["risk_percentile"], "tier": row["risk_tier"],
        "effective_tier": row["effective_tier"], "review_status": row["risk_review_status"],
    }


def list_item(conn: sqlite3.Connection, row: Mapping[str, Any]) -> dict[str, Any]:
    """PatientListItem from a LIST_SELECT row."""
    return {
        "patient_id": row["patient_id"], "encounter_id": row["encounter_id"], "mrn": row["mrn"],
        "name": full_name(row), "age": row["age"], "gender": row["gender"], "department": row["department"],
        "cohort": row["cohort"], "status": row["status"], "admit_date": row["admit_date"],
        "expected_discharge_date": row["expected_discharge_date"], "discharge_date": row["discharge_date"],
        "length_of_stay": row["time_in_hospital"], "primary_diagnosis": row["primary_diagnosis"],
        "primary_diagnosis_code": row["diag_1"], "outcome": row["outcome"], "risk": risk_brief(row),
        "coordinator": users.ref(conn, row["coordinator_id"]),
    }


def encounter_summary(row: Mapping[str, Any]) -> dict[str, Any]:
    """EncounterSummary from an encounters row."""
    return {
        "encounter_id": row["id"], "cohort": row["cohort"], "status": row["status"], "department": row["department"],
        "admit_date": row["admit_date"], "discharge_date": row["discharge_date"],
        "length_of_stay": row["time_in_hospital"], "primary_diagnosis": row["primary_diagnosis"],
        "outcome": row["outcome"], "risk": risk_brief(row),
    }


def list_items_by_ids(conn: sqlite3.Connection, encounter_ids: list[int]) -> list[dict[str, Any]]:
    if not encounter_ids:
        return []
    rows = conn.execute(
        LIST_SELECT + f" WHERE e.id IN ({','.join('?' for _ in encounter_ids)})", encounter_ids
    ).fetchall()
    by_id = {row["encounter_id"]: row for row in rows}
    return [list_item(conn, by_id[encounter_id]) for encounter_id in encounter_ids if encounter_id in by_id]


# ---- inserts ---------------------------------------------------------------------------------

def mrn_for(patient_id: int) -> str:
    """Deterministic, unique, non-sequential-looking MRN (multiplication modulo a prime)."""
    return f"MRN-{(patient_id * 1000003) % 9999991:07d}"


def insert_patient(conn: sqlite3.Connection, data: Mapping[str, Any]) -> int:
    cursor = conn.execute(
        "INSERT INTO patients (mrn, source_patient_nbr, first_name, last_name, gender, race, age, age_band,"
        " preferred_language, phone, email, lives_alone, has_caregiver, transport_barrier, source, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"TMP-{uuid.uuid4().hex}", data.get("source_patient_nbr"), data["first_name"], data["last_name"],
         data["gender"], data["race"], int(data["age"]), data["age_band"], data.get("preferred_language", "en"),
         data["phone"], data["email"], int(bool(data.get("lives_alone"))), int(bool(data.get("has_caregiver", True))),
         int(bool(data.get("transport_barrier"))), data.get("source", "seed"), data.get("created_at") or util.now_iso()),
    )
    patient_id = int(cursor.lastrowid or 0)
    conn.execute("UPDATE patients SET mrn = ? WHERE id = ?", (mrn_for(patient_id), patient_id))
    return patient_id


def insert_encounter(
    conn: sqlite3.Connection, *, patient_id: int, features: Mapping[str, Any], cohort: str, status: str,
    department: str, admit_date: str, expected_discharge_date: str | None, discharge_date: str | None,
    outcome: str = "unknown", outcome_source: str | None = None, coordinator_id: int | None = None,
    clinician_id: int | None = None, source_encounter_id: int | None = None, created_at: str | None = None,
) -> int:
    stamp = created_at or util.now_iso()
    conn.execute("UPDATE encounters SET is_latest = 0 WHERE patient_id = ? AND is_latest = 1", (patient_id,))
    cursor = conn.execute(
        "INSERT INTO encounters (patient_id, source_encounter_id, cohort, status, department, admit_date,"
        " expected_discharge_date, discharge_date, features_json, time_in_hospital, number_inpatient,"
        " number_emergency, num_medications, diag_1, primary_diagnosis, discharge_disposition_id, outcome,"
        " outcome_source, outcome_recorded_at, readmitted_at, coordinator_id, clinician_id, is_latest, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
        (patient_id, source_encounter_id, cohort, status, department, admit_date, expected_discharge_date,
         discharge_date, util.dumps(features), int(features["time_in_hospital"]), int(features["number_inpatient"]),
         int(features["number_emergency"]), int(features["num_medications"]), features.get("diag_1"),
         codes.icd9_description(features.get("diag_1")), int(features["discharge_disposition_id"]), outcome,
         outcome_source, stamp if outcome != "unknown" else None,
         None,  # the dataset has no readmission date; never invented
         coordinator_id, clinician_id, stamp, stamp),
    )
    return int(cursor.lastrowid or 0)


def update_feature_columns(conn: sqlite3.Connection, encounter_id: int, features: Mapping[str, Any]) -> None:
    conn.execute(
        "UPDATE encounters SET features_json = ?, time_in_hospital = ?, number_inpatient = ?, number_emergency = ?,"
        " num_medications = ?, diag_1 = ?, primary_diagnosis = ?, discharge_disposition_id = ?, updated_at = ?"
        " WHERE id = ?",
        (util.dumps(features), int(features["time_in_hospital"]), int(features["number_inpatient"]),
         int(features["number_emergency"]), int(features["num_medications"]), features.get("diag_1"),
         codes.icd9_description(features.get("diag_1")), int(features["discharge_disposition_id"]), util.now_iso(),
         encounter_id),
    )
