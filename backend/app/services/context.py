"""Builds the PatientContext handed to the AI layer (docs/INTERNAL_INTERFACES.md section 3).

The AI layer never touches the database: everything it knows about a patient is in this dict.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from app.common import codes
from app.config import settings
from app.contracts import PatientContext
from app.db import database
from app.services import records, scoring, users, util
from app.services.errors import NotFound


def build_patient_context(encounter_id: int, conn: sqlite3.Connection | None = None) -> PatientContext:
    """Assemble the full context for one encounter. Raises LookupError if the encounter is unknown
    or has not been scored yet."""
    own_connection = conn is None
    db = conn or database.connect()
    try:
        return _build(db, encounter_id)
    finally:
        if own_connection:
            db.close()


def _build(conn: sqlite3.Connection, encounter_id: int) -> PatientContext:
    try:
        encounter = records.get_encounter_row(conn, encounter_id)
    except NotFound as exc:
        raise LookupError(str(exc)) from exc
    patient = records.get_patient_row(conn, encounter["patient_id"])
    features: dict[str, Any] = records.features_of(encounter)
    assessment = scoring.current(conn, encounter_id)
    if assessment is None:
        raise LookupError(f"Encounter {encounter_id} has no risk assessment")

    coordinator = users.ref(conn, encounter["coordinator_id"])
    clinician = users.ref(conn, encounter["clinician_id"])

    plan_row = conn.execute(
        "SELECT id, status, source FROM intervention_plans WHERE encounter_id = ? AND is_current = 1"
        " ORDER BY version DESC LIMIT 1",
        (encounter_id,),
    ).fetchone()
    existing_plan = None
    if plan_row is not None:
        interventions = conn.execute(
            "SELECT type, title, status, priority FROM interventions WHERE plan_id = ? ORDER BY id", (plan_row["id"],)
        ).fetchall()
        existing_plan = {
            "id": plan_row["id"], "status": plan_row["status"], "source": plan_row["source"],
            "interventions": [dict(row) for row in interventions],
        }

    open_tasks = conn.execute(
        "SELECT id, type, title, due_at, status, outcome FROM followup_tasks WHERE encounter_id = ?"
        " AND status IN ('pending', 'in_progress') ORDER BY due_at",
        (encounter_id,),
    ).fetchall()
    closed_tasks = conn.execute(
        "SELECT id, type, title, due_at, status, outcome FROM followup_tasks WHERE encounter_id = ?"
        " AND status NOT IN ('pending', 'in_progress') ORDER BY updated_at DESC LIMIT 5",
        (encounter_id,),
    ).fetchall()

    context: PatientContext = {
        "patient": {
            "id": patient["id"], "mrn": patient["mrn"], "name": records.full_name(patient),
            "first_name": patient["first_name"], "age": patient["age"], "age_band": features.get("age_band", patient["age_band"]),
            "gender": patient["gender"], "race": patient["race"], "preferred_language": patient["preferred_language"],
            "phone": patient["phone"], "email": patient["email"], "lives_alone": bool(patient["lives_alone"]),
            "has_caregiver": bool(patient["has_caregiver"]), "transport_barrier": bool(patient["transport_barrier"]),
        },
        "encounter": {
            "id": encounter["id"], "status": encounter["status"], "department": encounter["department"],
            "admit_date": encounter["admit_date"], "discharge_date": encounter["discharge_date"],
            "expected_discharge_date": encounter["expected_discharge_date"],
            "length_of_stay": int(features.get("time_in_hospital") or encounter["time_in_hospital"]),
            "admission_type": codes.ADMISSION_TYPES.get(int(features.get("admission_type_id") or 0), "Not available"),
            "admission_source": codes.ADMISSION_SOURCES.get(int(features.get("admission_source_id") or 0), "Not available"),
            "discharge_disposition": codes.DISCHARGE_DISPOSITIONS.get(int(features.get("discharge_disposition_id") or 0), "Not available"),
            "payer": codes.PAYER_CODES.get(str(features.get("payer_code")), "Unknown"),
            "attending_clinician": clinician["name"] if clinician else None,
            "coordinator": coordinator["name"] if coordinator else None,
        },
        "features": features,  # type: ignore[typeddict-item]
        "diagnoses": records.diagnoses(features),  # type: ignore[typeddict-item]
        "medications": records.medications(features),  # type: ignore[typeddict-item]
        "risk": {
            "probability": assessment["probability"], "risk_score": assessment["risk_score"],
            "percentile": assessment["percentile"], "tier": assessment["tier"],
            "baseline_probability": assessment["baseline_probability"], "model_version": assessment["model_version"],
            "drivers": assessment["drivers"], "review_status": assessment["review_status"],
            "effective_tier": assessment["effective_tier"],
        },
        "flags": records.flags(patient, features),
        "existing_plan": existing_plan,  # type: ignore[typeddict-item]
        "followup_tasks": [dict(row) for row in (*open_tasks, *closed_tasks)],  # type: ignore[typeddict-item]
        "care_team": {
            "hospital_name": settings.hospital_name, "callback_phone": settings.callback_phone,
            "coordinator_name": coordinator["name"] if coordinator else None,
            "clinician_name": clinician["name"] if clinician else None,
        },
        "today": util.today_iso(),
    }
    return context
