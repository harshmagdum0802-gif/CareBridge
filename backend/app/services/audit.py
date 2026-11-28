"""Append-only audit log. Every state change in the service layer calls `log`."""
from __future__ import annotations

import sqlite3
from typing import Any, Mapping

from app.services import util
from app.services.users import SYSTEM_ACTOR

ACTION_TITLES: dict[str, str] = {
    "patient.created": "Patient admitted to the programme",
    "patient.csv_imported": "Patient imported from CSV",
    "encounter.updated": "Encounter updated",
    "encounter.assigned": "Care team assignment changed",
    "encounter.discharged": "Patient discharged",
    "encounter.outcome_recorded": "30-day outcome recorded",
    "risk.scored": "Readmission risk scored",
    "risk.reviewed": "Risk flag reviewed",
    "plan.generated": "Intervention plan drafted",
    "plan.reviewed": "Intervention plan reviewed",
    "intervention.created": "Intervention added",
    "intervention.updated": "Intervention updated",
    "intervention.deleted": "Intervention removed",
    "task.created": "Follow-up task created",
    "task.updated": "Follow-up task updated",
    "reminder.generated": "Reminder drafted",
    "reminder.updated": "Reminder edited",
    "reminder.sent": "Reminder sent (simulated)",
    "summary.generated": "Discharge summary drafted",
    "summary.edited": "Discharge summary edited",
    "summary.reviewed": "Discharge summary reviewed",
    "agent_run.started": "AI care team run started",
    "agent_run.completed": "AI care team run completed",
    "agent_run.failed": "AI care team run failed",
}


def log(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any] | None,
    action: str,
    entity_type: str,
    entity_id: int | None,
    summary: str,
    *,
    encounter_id: int | None = None,
    patient_id: int | None = None,
    details: Mapping[str, Any] | None = None,
) -> int:
    who = actor or SYSTEM_ACTOR
    cursor = conn.execute(
        "INSERT INTO audit_log (at, actor_id, actor_name, actor_role, action, entity_type, entity_id,"
        " encounter_id, patient_id, summary, details_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (util.now_iso(), who.get("id"), who.get("name", "System"), who.get("role", "system"), action, entity_type,
         entity_id, encounter_id, patient_id, summary, util.dumps(details) if details is not None else None),
    )
    return int(cursor.lastrowid or 0)


def _entry(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "at": row["at"], "actor_id": row["actor_id"], "actor_name": row["actor_name"],
        "actor_role": row["actor_role"], "action": row["action"], "entity_type": row["entity_type"],
        "entity_id": row["entity_id"], "encounter_id": row["encounter_id"], "patient_id": row["patient_id"],
        "patient_name": row["patient_name"], "summary": row["summary"],
        "details": util.loads(row["details_json"]),
    }


def list_entries(
    conn: sqlite3.Connection, *, encounter_id: int | None = None, patient_id: int | None = None,
    actor_id: int | None = None, actions: list[str] | None = None, entity_type: str | None = None,
    from_: str | None = None, to: str | None = None, q: str | None = None, page: int = 1, page_size: int = 25,
) -> dict[str, Any]:
    where = util.Where()
    if encounter_id is not None:
        where.add("a.encounter_id = ?", encounter_id)
    if patient_id is not None:
        where.add("a.patient_id = ?", patient_id)
    if actor_id is not None:
        where.add("a.actor_id = ?", actor_id)
    if entity_type:
        where.add("a.entity_type = ?", entity_type)
    if actions:
        parts: list[str] = []
        for action in actions:
            if action.endswith("*"):
                parts.append("a.action LIKE ? ESCAPE '\\'")
                where.params.append(action[:-1].replace("%", "\\%").replace("_", "\\_") + "%")
            else:
                parts.append("a.action = ?")
                where.params.append(action)
        where.clauses.append("(" + " OR ".join(parts) + ")")
    if from_:
        where.add("a.at >= ?", util.iso(util.parse_iso(from_)))
    if to:
        where.add("a.at <= ?", util.iso(util.parse_iso(to)))
    where.add_like(["a.summary", "a.actor_name", "a.action", "p.first_name || ' ' || p.last_name", "p.mrn"], q)
    base = " FROM audit_log a LEFT JOIN patients p ON p.id = a.patient_id" + where.sql
    total = conn.execute("SELECT COUNT(*)" + base, where.params).fetchone()[0]
    rows = conn.execute(
        "SELECT a.*, CASE WHEN p.id IS NULL THEN NULL ELSE p.first_name || ' ' || p.last_name END AS patient_name"
        + base + " ORDER BY a.at DESC, a.id DESC LIMIT ? OFFSET ?",
        [*where.params, page_size, (page - 1) * page_size],
    ).fetchall()
    return util.page_envelope([_entry(row) for row in rows], total, page, page_size)


def distinct_actions(conn: sqlite3.Connection) -> list[str]:
    return [row[0] for row in conn.execute("SELECT DISTINCT action FROM audit_log ORDER BY action")]


def timeline(conn: sqlite3.Connection, encounter_id: int, limit: int = 300) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM audit_log WHERE encounter_id = ? ORDER BY at DESC, id DESC LIMIT ?", (encounter_id, limit)
    ).fetchall()
    return [
        {
            "id": row["id"], "at": row["at"], "action": row["action"],
            "title": ACTION_TITLES.get(row["action"], row["action"].replace(".", " ").replace("_", " ").capitalize()),
            "description": row["summary"], "actor_name": row["actor_name"], "actor_role": row["actor_role"],
            "entity_type": row["entity_type"], "entity_id": row["entity_id"],
        }
        for row in rows
    ]
