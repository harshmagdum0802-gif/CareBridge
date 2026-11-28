"""Post-discharge follow-up tasks (state machine: ARCHITECTURE section 7.4) and encounter outcomes."""
from __future__ import annotations

import sqlite3
from typing import Any, Mapping

from app.common import catalog
from app.services import audit, records, users, util
from app.services.errors import Conflict, NotFound, ValidationFailed

OPEN_STATUSES = ("pending", "in_progress")
CLOSED_STATUSES = ("completed", "missed", "cancelled")
TASK_STATUSES = (*OPEN_STATUSES, *CLOSED_STATUSES)
TASK_OUTCOMES: dict[str, str] = {
    "reached_stable": "Reached: patient stable",
    "reached_issue_resolved": "Reached: issue found and resolved",
    "escalated_to_clinician": "Escalated to clinician",
    "no_answer": "No answer",
    "declined": "Patient declined",
    "readmitted": "Patient was readmitted",
    "appointment_booked": "Appointment booked",
    "completed_other": "Completed (other)",
}
TASK_CHANNELS = ("phone", "in_person", "video", "internal", "message")
OWNER_ROLES = ("coordinator", "clinician", "pharmacist", "nurse", "social_worker")
MAX_ATTEMPTS = 3
ALLOWED_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("in_progress", "completed", "missed", "cancelled"),
    "in_progress": ("completed", "missed", "cancelled"),
}

TASK_SELECT = (
    "SELECT t.*, p.first_name, p.last_name, p.mrn, p.phone, e.department, e.effective_tier"
    " FROM followup_tasks t JOIN patients p ON p.id = t.patient_id JOIN encounters e ON e.id = t.encounter_id"
)


def task_dict(conn: sqlite3.Connection, row: Mapping[str, Any]) -> dict[str, Any]:
    now_text = util.now_iso()
    overdue = row["status"] in OPEN_STATUSES and row["due_at"] < now_text
    days_overdue = 0
    if overdue:
        days_overdue = max(0, int((util.now() - util.parse_iso(row["due_at"])).total_seconds() // 86400))
    return {
        "id": row["id"], "encounter_id": row["encounter_id"], "patient_id": row["patient_id"],
        "patient_name": records.full_name(row), "mrn": row["mrn"], "phone": row["phone"],
        "department": row["department"], "effective_tier": row["effective_tier"] or "low",
        "intervention_id": row["intervention_id"], "type": row["type"], "title": row["title"],
        "description": row["description"], "channel": row["channel"], "owner_role": row["owner_role"],
        "assigned_to": users.ref(conn, row["assigned_to"]), "due_at": row["due_at"], "status": row["status"],
        "is_overdue": overdue, "days_overdue": days_overdue, "outcome": row["outcome"],
        "outcome_notes": row["outcome_notes"], "notes": row["notes"], "attempts": row["attempts"],
        "completed_at": row["completed_at"], "completed_by": users.ref(conn, row["completed_by"]),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def get_row(conn: sqlite3.Connection, task_id: int) -> sqlite3.Row:
    row = conn.execute(TASK_SELECT + " WHERE t.id = ?", (task_id,)).fetchone()
    if row is None:
        raise NotFound(f"Follow-up task {task_id} not found")
    return row


def get(conn: sqlite3.Connection, task_id: int) -> dict[str, Any]:
    return task_dict(conn, get_row(conn, task_id))


def for_encounter(conn: sqlite3.Connection, encounter_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(TASK_SELECT + " WHERE t.encounter_id = ? ORDER BY t.due_at, t.id", (encounter_id,)).fetchall()
    return [task_dict(conn, row) for row in rows]


# ---- create ------------------------------------------------------------------------------------

def create_task(
    conn: sqlite3.Connection, actor: Mapping[str, Any] | None, encounter: Mapping[str, Any], *, title: str,
    due_at: str, type: str = "custom", description: str = "", channel: str = "phone",
    owner_role: str = "coordinator", assigned_to: int | None = None, intervention_id: int | None = None,
    offset_days: int | None = None, notes: str | None = None, write_audit: bool = True,
) -> int:
    stamp = util.now_iso()
    cursor = conn.execute(
        "INSERT INTO followup_tasks (encounter_id, patient_id, intervention_id, type, title, description, channel,"
        " owner_role, assigned_to, due_at, offset_days, status, notes, attempts, created_by, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,'pending',?,0,?,?,?)",
        (encounter["id"], encounter["patient_id"], intervention_id, type, title, description, channel, owner_role,
         assigned_to, due_at, offset_days, notes, actor.get("id") if actor else None, stamp, stamp),
    )
    task_id = int(cursor.lastrowid or 0)
    if write_audit:
        audit.log(conn, actor, "task.created", "task", task_id, f"Follow-up task created: {title} (due {due_at[:10]})",
                  encounter_id=encounter["id"], patient_id=encounter["patient_id"],
                  details={"type": type, "due_at": due_at, "owner_role": owner_role, "assigned_to": assigned_to,
                           "intervention_id": intervention_id})
    return task_id


def create_from_request(conn: sqlite3.Connection, actor: Mapping[str, Any], data: Mapping[str, Any]) -> dict[str, Any]:
    encounter = records.get_encounter_row(conn, int(data["encounter_id"]))
    task_type = data.get("type") or "custom"
    item = catalog.CATALOG_BY_TYPE.get(task_type)
    if task_type != "custom" and item is None:
        raise ValidationFailed({"type": "must be a catalog intervention type or 'custom'"})
    intervention_id = data.get("intervention_id")
    if intervention_id is not None:
        owner = conn.execute("SELECT encounter_id FROM interventions WHERE id = ?", (intervention_id,)).fetchone()
        if owner is None or owner["encounter_id"] != encounter["id"]:
            raise ValidationFailed({"intervention_id": "intervention does not belong to this encounter"})
    owner_role = data.get("owner_role") or (item["owner_role"] if item else "coordinator")
    assigned_to = data["assigned_to"] if "assigned_to" in data else users.pick_for_role(conn, owner_role, encounter)
    users.require_exists(conn, assigned_to, "assigned_to")
    try:
        due_at = util.iso(util.parse_iso(str(data["due_at"])))
    except ValueError as exc:
        raise ValidationFailed({"due_at": "must be an ISO-8601 datetime"}) from exc
    task_id = create_task(
        conn, actor, encounter, title=str(data["title"]).strip(), due_at=due_at, type=task_type,
        description=data.get("description") or (item["description"] if item else ""),
        channel=data.get("channel") or (item["channel"] if item else "phone"), owner_role=owner_role,
        assigned_to=assigned_to, intervention_id=intervention_id, notes=data.get("notes"),
    )
    return get(conn, task_id)


# ---- list and summary ----------------------------------------------------------------------------

def list_tasks(
    conn: sqlite3.Connection, actor: Mapping[str, Any], *, statuses: list[str] | None = None, overdue: bool = False,
    due: str | None = None, assigned_to: str | None = None, owner_role: str | None = None,
    encounter_id: int | None = None, types: list[str] | None = None, tiers: list[str] | None = None,
    departments: list[str] | None = None, due_from: str | None = None, due_to: str | None = None,
    q: str | None = None, sort: str = "due_at", order: str | None = None, page: int = 1, page_size: int = 25,
) -> dict[str, Any]:
    where = util.Where()
    now_text = util.now_iso()
    today = util.today_iso()
    where.add_in("t.status", statuses or [])
    if overdue or due == "overdue":
        where.add("t.status IN ('pending','in_progress') AND t.due_at < ?", now_text)
    if due == "today":
        where.add("t.status IN ('pending','in_progress') AND substr(t.due_at, 1, 10) = ?", today)
    elif due == "week":
        where.add("t.status IN ('pending','in_progress') AND substr(t.due_at, 1, 10) BETWEEN ? AND ?",
                  today, util.add_days(today, 6))
    assignee_filter = _assignee_clause(actor, assigned_to)
    if assignee_filter:
        where.add(*assignee_filter)
    if owner_role:
        where.add("t.owner_role = ?", owner_role)
    if encounter_id is not None:
        where.add("t.encounter_id = ?", encounter_id)
    where.add_in("t.type", types or [])
    where.add_in("e.effective_tier", tiers or [])
    where.add_in("e.department", departments or [])
    if due_from:
        where.add("substr(t.due_at, 1, 10) >= ?", due_from[:10])
    if due_to:
        where.add("substr(t.due_at, 1, 10) <= ?", due_to[:10])
    where.add_like(["p.first_name || ' ' || p.last_name", "p.mrn", "t.title"], q)

    direction = util.order_direction(order, "asc")
    order_sql = {
        "due_at": f"t.due_at {direction}, t.id {direction}",
        "tier": "CASE e.effective_tier WHEN 'critical' THEN 3 WHEN 'high' THEN 2 WHEN 'moderate' THEN 1 ELSE 0 END "
                f"{'DESC' if order is None else direction}, t.due_at ASC",
        "status": f"t.status {direction}, t.due_at ASC",
    }.get(sort, f"t.due_at {direction}, t.id {direction}")
    count_sql = ("SELECT COUNT(*) FROM followup_tasks t JOIN patients p ON p.id = t.patient_id"
                 " JOIN encounters e ON e.id = t.encounter_id" + where.sql)
    total = conn.execute(count_sql, where.params).fetchone()[0]
    rows = conn.execute(
        TASK_SELECT + where.sql + f" ORDER BY {order_sql} LIMIT ? OFFSET ?",
        [*where.params, page_size, (page - 1) * page_size],
    ).fetchall()
    result = util.page_envelope([task_dict(conn, row) for row in rows], total, page, page_size)
    result["summary"] = summary(conn, actor, assigned_to)
    return result


def _assignee_clause(actor: Mapping[str, Any], assigned_to: str | None) -> tuple[Any, ...] | None:
    if assigned_to is None or assigned_to == "":
        return None
    if assigned_to == "none":
        return ("t.assigned_to IS NULL",)
    if assigned_to == "me":
        return ("t.assigned_to = ?", actor["id"])
    try:
        return ("t.assigned_to = ?", int(assigned_to))
    except ValueError as exc:
        from app.services.errors import BadRequest

        raise BadRequest("assigned_to must be a user id, 'none' or 'me'") from exc


def summary(conn: sqlite3.Connection, actor: Mapping[str, Any], assigned_to: str | None = None) -> dict[str, Any]:
    clause = _assignee_clause(actor, assigned_to)
    extra, params = ("", [])
    if clause:
        extra, params = " AND " + clause[0], list(clause[1:])
    now_text, today = util.now_iso(), util.today_iso()
    week_ago = util.iso(util.now() - _days(7))
    month_ago = util.iso(util.now() - _days(30))
    row = conn.execute(
        "SELECT"
        " SUM(CASE WHEN t.status IN ('pending','in_progress') THEN 1 ELSE 0 END) AS open,"
        " SUM(CASE WHEN t.status IN ('pending','in_progress') AND t.due_at < ? THEN 1 ELSE 0 END) AS overdue,"
        " SUM(CASE WHEN t.status IN ('pending','in_progress') AND substr(t.due_at,1,10) = ? THEN 1 ELSE 0 END) AS due_today,"
        " SUM(CASE WHEN t.status IN ('pending','in_progress') AND substr(t.due_at,1,10) BETWEEN ? AND ? THEN 1 ELSE 0 END) AS due_week,"
        " SUM(CASE WHEN t.status = 'completed' AND t.completed_at >= ? THEN 1 ELSE 0 END) AS completed_7d,"
        " SUM(CASE WHEN t.status = 'missed' AND t.updated_at >= ? THEN 1 ELSE 0 END) AS missed_7d,"
        " SUM(CASE WHEN t.status = 'completed' AND t.completed_at >= ? THEN 1 ELSE 0 END) AS completed_30d,"
        " SUM(CASE WHEN t.status = 'missed' AND t.updated_at >= ? THEN 1 ELSE 0 END) AS missed_30d"
        " FROM followup_tasks t WHERE 1 = 1" + extra,
        [now_text, today, today, util.add_days(today, 6), week_ago, week_ago, month_ago, month_ago, *params],
    ).fetchone()
    by_status = {status: 0 for status in TASK_STATUSES}
    for item in conn.execute("SELECT t.status, COUNT(*) AS n FROM followup_tasks t WHERE 1 = 1" + extra
                             + " GROUP BY t.status", params):
        by_status[item["status"]] = item["n"]
    by_outcome = {outcome: 0 for outcome in TASK_OUTCOMES}
    for item in conn.execute("SELECT t.outcome, COUNT(*) AS n FROM followup_tasks t WHERE t.outcome IS NOT NULL"
                             + extra + " GROUP BY t.outcome", params):
        if item["outcome"] in by_outcome:
            by_outcome[item["outcome"]] = item["n"]
    completed_30d, missed_30d = row["completed_30d"] or 0, row["missed_30d"] or 0
    return {
        "open": row["open"] or 0, "overdue": row["overdue"] or 0, "due_today": row["due_today"] or 0,
        "due_this_week": row["due_week"] or 0, "completed_7d": row["completed_7d"] or 0,
        "missed_7d": row["missed_7d"] or 0,
        "completion_rate_30d": util.ratio_or_none(completed_30d, completed_30d + missed_30d),
        "by_status": by_status, "by_outcome": by_outcome,
    }


def _days(count: int) -> Any:
    from datetime import timedelta

    return timedelta(days=count)


# ---- update ----------------------------------------------------------------------------------------

def update(conn: sqlite3.Connection, actor: Mapping[str, Any], task_id: int, changes: Mapping[str, Any]) -> dict[str, Any]:
    row = get_row(conn, task_id)
    encounter = records.get_encounter_row(conn, row["encounter_id"])
    current_status = row["status"]
    new_status = changes.get("status")
    outcome = changes.get("outcome")
    if current_status in CLOSED_STATUSES and ((new_status and new_status != current_status) or outcome):
        raise Conflict(f"Task is already {current_status} and cannot change status or outcome")

    updates: dict[str, Any] = {}
    for field in ("title", "description", "notes", "outcome_notes"):
        if field in changes and changes[field] is not None:
            updates[field] = changes[field]
    if "assigned_to" in changes:
        users.require_exists(conn, changes["assigned_to"], "assigned_to")
        updates["assigned_to"] = changes["assigned_to"]
    if changes.get("due_at"):
        try:
            updates["due_at"] = util.iso(util.parse_iso(str(changes["due_at"])))
        except ValueError as exc:
            raise ValidationFailed({"due_at": "must be an ISO-8601 datetime"}) from exc

    escalate = record_readmission = False
    stamp = util.now_iso()
    if outcome == "no_answer" and new_status in (None, "pending", "in_progress", "completed", "missed"):
        attempts = row["attempts"] + 1
        updates["attempts"] = attempts
        updates["outcome"] = "no_answer"
        if attempts >= MAX_ATTEMPTS or new_status == "missed":
            updates["status"] = "missed"
        else:
            updates["status"] = "pending"
            base = max(row["due_at"][:10], util.today_iso())
            updates["due_at"] = util.due_at_for(util.add_days(base, 1))
    elif new_status == "completed" or (outcome and new_status is None):
        if not outcome:
            raise ValidationFailed({"outcome": "is required when status is completed"})
        updates.update(status="completed", outcome=outcome, completed_at=stamp, completed_by=actor.get("id"),
                       attempts=row["attempts"] + 1)
        escalate = outcome == "escalated_to_clinician"
        record_readmission = outcome == "readmitted"
    elif new_status and new_status != current_status:
        if new_status not in ALLOWED_TRANSITIONS.get(current_status, ()):
            raise Conflict(f"Invalid task transition {current_status} -> {new_status}")
        updates["status"] = new_status
        if outcome:
            updates["outcome"] = outcome

    if not updates:
        return task_dict(conn, row)
    updates["updated_at"] = stamp
    assignments = ", ".join(f"{column} = ?" for column in updates)      # column names are code constants
    conn.execute(f"UPDATE followup_tasks SET {assignments} WHERE id = ?", [*updates.values(), task_id])

    final_status = updates.get("status", current_status)
    summary_text = f"Task '{row['title']}'"
    if final_status != current_status:
        summary_text += f" {current_status} -> {final_status}"
    elif updates.get("outcome") == "no_answer":
        summary_text += f": no answer (attempt {updates['attempts']} of {MAX_ATTEMPTS}), rescheduled to {updates['due_at'][:10]}"
    else:
        summary_text += " updated"
    if updates.get("outcome") and final_status != "pending":
        summary_text += f" with outcome: {TASK_OUTCOMES.get(updates['outcome'], updates['outcome'])}"
    audit.log(
        conn, actor, "task.updated", "task", task_id, summary_text, encounter_id=row["encounter_id"],
        patient_id=row["patient_id"],
        details={"before": {"status": current_status, "outcome": row["outcome"], "due_at": row["due_at"],
                            "assigned_to": row["assigned_to"], "attempts": row["attempts"]},
                 "after": {key: value for key, value in updates.items() if key != "updated_at"}},
    )

    if row["intervention_id"] is not None:
        sync_intervention_status(conn, row["intervention_id"])
    if escalate:
        clinician_id = encounter["clinician_id"] or (users.by_role(conn, "clinician") or [None])[0]
        create_task(
            conn, actor, encounter, title=f"Clinician escalation: review {records.full_name(row)}",
            description=("Escalated from follow-up task '" + row["title"] + "'. "
                         + (changes.get("outcome_notes") or row["outcome_notes"] or "See task notes.")),
            due_at=util.due_at_for(util.today()), type="custom", channel="internal", owner_role="clinician",
            assigned_to=clinician_id,
        )
    if record_readmission and encounter["outcome"] != "readmitted_30d":
        record_encounter_outcome(conn, actor, encounter["id"], "readmitted_30d", None,
                                 f"Recorded from follow-up task '{row['title']}'")
    return get(conn, task_id)


def sync_intervention_status(conn: sqlite3.Connection, intervention_id: int) -> None:
    """approved -> in_progress when a task starts or completes; -> completed when every task is closed
    and at least one was completed (ARCHITECTURE 7.2)."""
    intervention = conn.execute("SELECT id, status FROM interventions WHERE id = ?", (intervention_id,)).fetchone()
    if intervention is None or intervention["status"] not in ("approved", "in_progress"):
        return
    statuses = [row["status"] for row in conn.execute(
        "SELECT status FROM followup_tasks WHERE intervention_id = ?", (intervention_id,))]
    if not statuses:
        return
    stamp = util.now_iso()
    if all(status in CLOSED_STATUSES for status in statuses) and "completed" in statuses:
        conn.execute("UPDATE interventions SET status = 'completed', completed_at = ?, updated_at = ? WHERE id = ?",
                     (stamp, stamp, intervention_id))
    elif any(status in ("in_progress", "completed") for status in statuses) and intervention["status"] == "approved":
        conn.execute("UPDATE interventions SET status = 'in_progress', updated_at = ? WHERE id = ?",
                     (stamp, intervention_id))


def cancel_open_tasks(
    conn: sqlite3.Connection, actor: Mapping[str, Any] | None, *, encounter_id: int | None = None,
    intervention_ids: list[int] | None = None, reason: str,
) -> list[int]:
    where = util.Where().add("status IN ('pending','in_progress')")
    if encounter_id is not None:
        where.add("encounter_id = ?", encounter_id)
    if intervention_ids is not None:
        if not intervention_ids:
            return []
        where.add_in("intervention_id", intervention_ids)
    rows = conn.execute("SELECT id, encounter_id, patient_id, title FROM followup_tasks" + where.sql, where.params).fetchall()
    stamp = util.now_iso()
    for row in rows:
        conn.execute("UPDATE followup_tasks SET status = 'cancelled', updated_at = ? WHERE id = ?", (stamp, row["id"]))
        audit.log(conn, actor, "task.updated", "task", row["id"], f"Task '{row['title']}' cancelled: {reason}",
                  encounter_id=row["encounter_id"], patient_id=row["patient_id"],
                  details={"after": {"status": "cancelled"}, "reason": reason})
    return [row["id"] for row in rows]


def record_encounter_outcome(
    conn: sqlite3.Connection, actor: Mapping[str, Any] | None, encounter_id: int, outcome: str,
    readmitted_at: str | None, notes: str | None,
) -> list[int]:
    """Set the 30-day outcome of an encounter and close its remaining follow-up tasks."""
    encounter = records.get_encounter_row(conn, encounter_id)
    stamp = util.now_iso()
    readmit_date = (readmitted_at or util.today_iso()) if outcome == "readmitted_30d" else None
    conn.execute(
        "UPDATE encounters SET outcome = ?, outcome_source = 'manual', outcome_recorded_at = ?, readmitted_at = ?,"
        " updated_at = ? WHERE id = ?",
        (outcome, stamp, readmit_date, stamp, encounter_id),
    )
    label = "readmitted within 30 days" if outcome == "readmitted_30d" else "not readmitted within 30 days"
    audit.log(conn, actor, "encounter.outcome_recorded", "encounter", encounter_id, f"Outcome recorded: {label}",
              encounter_id=encounter_id, patient_id=encounter["patient_id"],
              details={"before": {"outcome": encounter["outcome"]}, "after": {"outcome": outcome,
                       "readmitted_at": readmit_date}, "notes": notes})
    return cancel_open_tasks(conn, actor, encounter_id=encounter_id, reason=f"outcome recorded ({label})")
