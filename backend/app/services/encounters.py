"""Patient directory, the Patient 360 payload, and encounter life-cycle actions."""
from __future__ import annotations

import sqlite3
from typing import Any, Mapping

from app.common import codes
from app.contracts import LANGUAGES
from app.services import (agent_runs, audit, followups, ingestion, plans, records, reminders, reviews, scoring,
                          summaries, users, util, worklist)
from app.services.errors import BadRequest, Conflict, ValidationFailed

_SORTS = {
    "risk": "e.risk_probability {dir}, e.id {dir}",
    "name": "p.last_name {dir}, p.first_name {dir}",
    "admit_date": "e.admit_date {dir}, e.id {dir}",
    "discharge_date": "COALESCE(e.discharge_date, e.expected_discharge_date) {dir}, e.id {dir}",
    "department": "e.department {dir}, e.risk_probability DESC",
}


def list_patients(
    conn: sqlite3.Connection, *, q: str | None = None, cohort: str = "active", status: str | None = None,
    tiers: list[str] | None = None, departments: list[str] | None = None, coordinator_id: str | None = None,
    outcome: str | None = None, sort: str = "risk", order: str | None = None, page: int = 1, page_size: int = 25,
) -> dict[str, Any]:
    if cohort not in ("active", "historical", "all"):
        raise BadRequest("cohort must be active, historical or all")
    where = util.Where().add("e.is_latest = 1")
    if cohort != "all":
        where.add("e.cohort = ?", cohort)
    if status:
        where.add("e.status = ?", status)
    where.add_in("e.effective_tier", tiers or [])
    where.add_in("e.department", departments or [])
    if coordinator_id == "none":
        where.add("e.coordinator_id IS NULL")
    elif coordinator_id:
        try:
            where.add("e.coordinator_id = ?", int(coordinator_id))
        except ValueError as exc:
            raise BadRequest("coordinator_id must be a user id or 'none'") from exc
    if outcome:
        where.add("e.outcome = ?", outcome)
    where.add_like(["p.first_name || ' ' || p.last_name", "p.mrn", "e.primary_diagnosis", "e.diag_1"], q)
    direction = util.order_direction(order, "asc" if sort in ("name", "department") else "desc")
    order_sql = _SORTS.get(sort, _SORTS["risk"]).format(dir=direction)       # fixed fragments only
    total = conn.execute(
        "SELECT COUNT(*) FROM encounters e JOIN patients p ON p.id = e.patient_id" + where.sql, where.params
    ).fetchone()[0]
    rows = conn.execute(
        records.LIST_SELECT + where.sql + f" ORDER BY {order_sql} LIMIT ? OFFSET ?",
        [*where.params, page_size, (page - 1) * page_size],
    ).fetchall()
    return util.page_envelope([records.list_item(conn, row) for row in rows], total, page, page_size)


def patient_detail(conn: sqlite3.Connection, patient_id: int) -> dict[str, Any]:
    patient = records.get_patient_row(conn, patient_id)
    rows = conn.execute(
        "SELECT * FROM encounters WHERE patient_id = ? ORDER BY is_latest DESC, admit_date DESC, id DESC", (patient_id,)
    ).fetchall()
    return {
        "patient": records.patient_dict(patient),
        "current_encounter_id": rows[0]["id"] if rows else 0,
        "encounters": [records.encounter_summary(row) for row in rows],
    }


def detail(conn: sqlite3.Connection, encounter_id: int) -> dict[str, Any]:
    """EncounterDetail: everything the Patient 360 screen needs in one call."""
    encounter = records.get_encounter_row(conn, encounter_id)
    patient = records.get_patient_row(conn, encounter["patient_id"])
    features = records.features_of(encounter)
    others = conn.execute(
        "SELECT * FROM encounters WHERE patient_id = ? AND id != ? ORDER BY admit_date DESC, id DESC",
        (encounter["patient_id"], encounter_id),
    ).fetchall()
    return {
        "encounter": records.encounter_dict(conn, encounter), "patient": records.patient_dict(patient),
        "features": features, "diagnoses": records.diagnoses(features), "medications": records.medications(features),
        "flags": records.flags(patient, features), "risk": scoring.current(conn, encounter_id),
        "plan": plans.current(conn, encounter_id), "active_plan_id": plans.active_plan_id(conn, encounter_id),
        "tasks": followups.for_encounter(conn, encounter_id), "reminders": reminders.for_encounter(conn, encounter_id),
        "discharge_summaries": summaries.for_encounter(conn, encounter_id),
        "latest_agent_run": agent_runs.latest_for_encounter(conn, encounter_id),
        "pending_reviews": reviews.pending_refs(conn, encounter_id),
        "other_encounters": [records.encounter_summary(row) for row in others],
    }


# ---- life-cycle ------------------------------------------------------------------------------------------------

def rescore(conn: sqlite3.Connection, actor: Mapping[str, Any], encounter_id: int) -> dict[str, Any]:
    scoring.score_encounter(conn, encounter_id, "rescore", actor)
    return scoring.require_current(conn, encounter_id)


def update(conn: sqlite3.Connection, actor: Mapping[str, Any], encounter_id: int, changes: Mapping[str, Any]) -> dict[str, Any]:
    encounter = records.get_encounter_row(conn, encounter_id)
    patient = records.get_patient_row(conn, encounter["patient_id"])
    changed: dict[str, Any] = {}
    errors: dict[str, str] = {}

    new_features = None
    if changes.get("features"):
        current = records.features_of(encounter)
        candidate = ingestion.clean_features({**current, **changes["features"]})
        if candidate != current:
            new_features = candidate
            changed["features"] = sorted(key for key in candidate if candidate[key] != current.get(key))

    if "coordinator_id" in changes and changes["coordinator_id"] != encounter["coordinator_id"]:
        coordinator = users.directory(conn).get(changes["coordinator_id"]) if changes["coordinator_id"] is not None else None
        if changes["coordinator_id"] is not None and (coordinator is None or coordinator["role"] != "coordinator"):
            errors["coordinator_id"] = "must be the id of a care coordinator"
    if "clinician_id" in changes and changes["clinician_id"] != encounter["clinician_id"]:
        clinician = users.directory(conn).get(changes["clinician_id"]) if changes["clinician_id"] is not None else None
        if changes["clinician_id"] is not None and (clinician is None or clinician["role"] != "clinician"):
            errors["clinician_id"] = "must be the id of a clinician"
    if changes.get("department") is not None and changes["department"] not in codes.DEPARTMENTS:
        errors["department"] = "is not a known department"
    expected = None
    if changes.get("expected_discharge_date"):
        try:
            expected = util.parse_date(str(changes["expected_discharge_date"])).isoformat()
        except ValueError:
            errors["expected_discharge_date"] = "must be a date (YYYY-MM-DD)"
        else:
            if expected < encounter["admit_date"]:
                errors["expected_discharge_date"] = "cannot be before the admission date"
    person = {key: value for key, value in (changes.get("patient") or {}).items() if value is not None}
    if "preferred_language" in person and person["preferred_language"] not in LANGUAGES:
        errors["patient.preferred_language"] = f"must be one of {', '.join(LANGUAGES)}"
    for key in ("first_name", "last_name"):
        if key in person and not str(person[key]).strip():
            errors[f"patient.{key}"] = "must not be empty"
    if errors:
        raise ValidationFailed(errors)

    stamp = util.now_iso()
    if "coordinator_id" in changes and changes["coordinator_id"] != encounter["coordinator_id"]:
        worklist.set_coordinator(conn, actor, encounter, changes["coordinator_id"])
    if "clinician_id" in changes and changes["clinician_id"] != encounter["clinician_id"]:
        conn.execute("UPDATE encounters SET clinician_id = ?, updated_at = ? WHERE id = ?",
                     (changes["clinician_id"], stamp, encounter_id))
        after = users.ref(conn, changes["clinician_id"])
        audit.log(conn, actor, "encounter.assigned", "encounter", encounter_id,
                  f"Attending clinician {'set to ' + after['name'] if after else 'cleared'}",
                  encounter_id=encounter_id, patient_id=encounter["patient_id"],
                  details={"before": {"clinician_id": encounter["clinician_id"]},
                           "after": {"clinician_id": changes["clinician_id"]}})
    if expected and expected != encounter["expected_discharge_date"]:
        conn.execute("UPDATE encounters SET expected_discharge_date = ?, updated_at = ? WHERE id = ?",
                     (expected, stamp, encounter_id))
        changed["expected_discharge_date"] = expected
    if changes.get("department") and changes["department"] != encounter["department"]:
        conn.execute("UPDATE encounters SET department = ?, updated_at = ? WHERE id = ?",
                     (changes["department"], stamp, encounter_id))
        changed["department"] = changes["department"]
    patient_updates = {
        key: (int(bool(value)) if key in ("lives_alone", "has_caregiver", "transport_barrier") else str(value).strip())
        for key, value in person.items()
        if key in ("first_name", "last_name", "preferred_language", "phone", "email", "lives_alone", "has_caregiver",
                   "transport_barrier") and value != patient[key]
    }
    if patient_updates:
        assignments = ", ".join(f"{column} = ?" for column in patient_updates)     # column names are code constants
        conn.execute(f"UPDATE patients SET {assignments} WHERE id = ?", [*patient_updates.values(), patient["id"]])
        changed["patient"] = sorted(patient_updates)
    if new_features is not None:
        records.update_feature_columns(conn, encounter_id, new_features)
    if changed:
        parts = []
        if "features" in changed:
            parts.append("clinical data (" + ", ".join(changed["features"]) + ")")
        if "patient" in changed:
            parts.append("patient details (" + ", ".join(changed["patient"]) + ")")
        parts += [key.replace("_", " ") for key in changed if key not in ("features", "patient")]
        audit.log(conn, actor, "encounter.updated", "encounter", encounter_id, "Updated " + "; ".join(parts),
                  encounter_id=encounter_id, patient_id=encounter["patient_id"], details={"changed": changed})
    if new_features is not None:
        scoring.score_encounter(conn, encounter_id, "feature_update", actor)
    return detail(conn, encounter_id)


def discharge(conn: sqlite3.Connection, actor: Mapping[str, Any], encounter_id: int, data: Mapping[str, Any]) -> dict[str, Any]:
    encounter = records.get_encounter_row(conn, encounter_id)
    if encounter["status"] == "discharged":
        raise Conflict("The patient is already discharged")
    today = util.today_iso()
    try:
        discharge_date = util.parse_date(str(data["discharge_date"])).isoformat() if data.get("discharge_date") else today
    except ValueError as exc:
        raise ValidationFailed({"discharge_date": "must be a date (YYYY-MM-DD)"}) from exc
    if discharge_date < encounter["admit_date"]:
        raise ValidationFailed({"discharge_date": "cannot be before the admission date"})
    if discharge_date > today:
        raise ValidationFailed({"discharge_date": "cannot be in the future"})
    features = records.features_of(encounter)
    disposition = data.get("discharge_disposition_id")
    rescore_needed = False
    if disposition is not None and int(disposition) != int(features["discharge_disposition_id"]):
        if int(disposition) not in codes.DISCHARGE_DISPOSITIONS:
            raise ValidationFailed({"discharge_disposition_id": "is not a known discharge disposition"})
        features = ingestion.clean_features({**features, "discharge_disposition_id": int(disposition)}, prefix="")
        records.update_feature_columns(conn, encounter_id, features)
        rescore_needed = True
    stamp = util.now_iso()
    conn.execute("UPDATE encounters SET status = 'discharged', discharge_date = ?, updated_at = ? WHERE id = ?",
                 (discharge_date, stamp, encounter_id))
    # Tasks and interventions scheduled relative to the expected date now follow the real one.
    moved = 0
    for task in conn.execute(
        "SELECT id, offset_days FROM followup_tasks WHERE encounter_id = ? AND status IN ('pending','in_progress')"
        " AND offset_days IS NOT NULL AND offset_days > 0", (encounter_id,)).fetchall():
        due = max(util.add_days(discharge_date, task["offset_days"]), today)
        conn.execute("UPDATE followup_tasks SET due_at = ?, updated_at = ? WHERE id = ?",
                     (util.due_at_for(due), stamp, task["id"]))
        moved += 1
    for intervention in conn.execute(
        "SELECT id, due_in_days FROM interventions WHERE encounter_id = ? AND status IN ('proposed','approved','in_progress')"
        " AND due_in_days > 0", (encounter_id,)).fetchall():
        conn.execute("UPDATE interventions SET due_date = ? WHERE id = ?",
                     (max(util.add_days(discharge_date, intervention["due_in_days"]), today), intervention["id"]))
    audit.log(conn, actor, "encounter.discharged", "encounter", encounter_id,
              f"Discharged on {discharge_date} ({codes.DISCHARGE_DISPOSITIONS.get(int(features['discharge_disposition_id']), 'unknown')});"
              f" 30-day follow-up window ends {util.add_days(discharge_date, 30)}"
              + (f"; {moved} follow-up task{'s' if moved != 1 else ''} rescheduled" if moved else ""),
              encounter_id=encounter_id, patient_id=encounter["patient_id"],
              details={"before": {"status": "inpatient", "expected_discharge_date": encounter["expected_discharge_date"]},
                       "after": {"status": "discharged", "discharge_date": discharge_date}})
    if rescore_needed:
        scoring.score_encounter(conn, encounter_id, "feature_update", actor)
    return detail(conn, encounter_id)


def record_outcome(conn: sqlite3.Connection, actor: Mapping[str, Any], encounter_id: int, data: Mapping[str, Any]) -> dict[str, Any]:
    encounter = records.get_encounter_row(conn, encounter_id)
    outcome = data.get("outcome")
    if outcome not in ("readmitted_30d", "not_readmitted"):
        raise ValidationFailed({"outcome": "must be readmitted_30d or not_readmitted"})
    if encounter["status"] != "discharged":
        raise Conflict("A 30-day outcome can only be recorded after discharge")
    readmitted_at = None
    if outcome == "readmitted_30d" and data.get("readmitted_at"):
        try:
            readmitted_at = util.parse_date(str(data["readmitted_at"])).isoformat()
        except ValueError as exc:
            raise ValidationFailed({"readmitted_at": "must be a date (YYYY-MM-DD)"}) from exc
        if readmitted_at < (encounter["discharge_date"] or readmitted_at):
            raise ValidationFailed({"readmitted_at": "cannot be before the discharge date"})
    followups.record_encounter_outcome(conn, actor, encounter_id, outcome, readmitted_at, data.get("notes"))
    return detail(conn, encounter_id)
