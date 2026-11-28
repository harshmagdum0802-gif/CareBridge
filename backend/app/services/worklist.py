"""Risk-based prioritised worklist for care coordinators (priority formula: ARCHITECTURE section 6)."""
from __future__ import annotations

import csv
import io
import sqlite3
from typing import Any, Mapping

from app.contracts import RISK_TIERS
from app.services import audit, records, users, util
from app.services.errors import BadRequest, NotFound, ValidationFailed

_BASE_SELECT = (
    "SELECT e.id AS encounter_id, e.patient_id, e.cohort, e.status, e.department, e.admit_date,"
    " e.expected_discharge_date, e.discharge_date, e.time_in_hospital, e.primary_diagnosis, e.diag_1, e.outcome,"
    " e.coordinator_id, e.clinician_id, e.current_assessment_id, e.risk_probability, e.risk_score,"
    " e.risk_percentile, e.risk_tier, e.effective_tier, e.risk_review_status,"
    " p.mrn, p.first_name, p.last_name, p.age, p.gender,"
    " ra.created_at AS assessment_created_at,"
    " pl.id AS plan_id, pl.status AS plan_status, pl.source AS plan_source, pl.created_at AS plan_created_at,"
    " (SELECT COUNT(*) FROM discharge_summaries s WHERE s.encounter_id = e.id AND s.is_current = 1"
    "   AND s.status = 'draft') AS pending_summaries,"
    " (SELECT MIN(s.created_at) FROM discharge_summaries s WHERE s.encounter_id = e.id AND s.is_current = 1"
    "   AND s.status = 'draft') AS summary_waiting_since,"
    " COALESCE(tk.open_tasks, 0) AS open_tasks, COALESCE(tk.overdue_tasks, 0) AS overdue_tasks,"
    " tk.next_task_due AS next_task_due"
    " FROM encounters e JOIN patients p ON p.id = e.patient_id"
    " LEFT JOIN risk_assessments ra ON ra.id = e.current_assessment_id"
    " LEFT JOIN intervention_plans pl ON pl.encounter_id = e.id AND pl.is_current = 1"
    " LEFT JOIN (SELECT encounter_id, COUNT(*) AS open_tasks,"
    "   SUM(CASE WHEN due_at < ? THEN 1 ELSE 0 END) AS overdue_tasks, MIN(due_at) AS next_task_due"
    "   FROM followup_tasks WHERE status IN ('pending','in_progress') GROUP BY encounter_id) tk"
    "   ON tk.encounter_id = e.id"
)


def base_rows(conn: sqlite3.Connection, where_sql: str, params: list[Any]) -> list[dict[str, Any]]:
    """Encounter rows with review / task aggregates and the computed priority.
    `where_sql` is a code constant (starting with ' WHERE ...'); values are bound."""
    rows = conn.execute(_BASE_SELECT + where_sql, [util.now_iso(), *params]).fetchall()
    today = util.today()
    result = []
    for row in rows:
        item = dict(row)
        item["flag_pending"] = row["risk_review_status"] == "pending"
        item["plan_pending"] = row["plan_status"] == "pending_review"
        item["pending_reviews"] = int(item["flag_pending"]) + int(item["plan_pending"]) + row["pending_summaries"]
        item["days_to_discharge"] = (
            util.days_between(today, row["expected_discharge_date"])
            if row["status"] == "inpatient" and row["expected_discharge_date"] else None
        )
        item["days_since_discharge"] = (
            util.days_between(row["discharge_date"], today) if row["discharge_date"] else None
        )
        item["priority_score"], item["priority_reasons"] = priority(item)
        result.append(item)
    return result


def priority(item: Mapping[str, Any]) -> tuple[int, list[str]]:
    """priority = min(100, round(0.70 * percentile + urgency + review + overdue + unassigned))."""
    percentile = float(item["risk_percentile"] or 0.0)
    reasons: list[str] = []
    if percentile >= 80:
        reasons.append(f"Risk in the top {max(1, round(100 - percentile))}% of patients")
    elif percentile >= 50:
        reasons.append(f"Above-median risk ({percentile:.0f}th percentile)")

    urgency = 0
    to_discharge, since = item["days_to_discharge"], item["days_since_discharge"]
    if item["status"] == "inpatient":
        if to_discharge is not None and to_discharge <= 1:
            urgency = 12
            reasons.append("Expected discharge date has passed" if to_discharge < 0 else
                           "Discharge expected today" if to_discharge == 0 else "Discharge expected within 24 hours")
    elif since is not None:
        if since <= 7:
            urgency = 10
            reasons.append(f"Discharged {since} day{'s' if since != 1 else ''} ago (first week is the highest-risk period)")
        elif since <= 14:
            urgency = 5
            reasons.append(f"Discharged {since} days ago (second week after discharge)")

    review = 0
    if item["flag_pending"] or item["plan_pending"]:
        review = 8
        reasons.append("Awaiting clinician review")

    overdue_tasks = int(item["overdue_tasks"] or 0)
    overdue = min(10, 5 * overdue_tasks)
    if overdue_tasks:
        reasons.append(f"{overdue_tasks} overdue follow-up task{'s' if overdue_tasks != 1 else ''}")

    unassigned = 0
    if item["coordinator_id"] is None:
        unassigned = 3
        reasons.append("No coordinator assigned")
    return min(100, round(0.70 * percentile + urgency + review + overdue + unassigned)), reasons


def priority_for(conn: sqlite3.Connection, encounter_id: int) -> int:
    rows = base_rows(conn, " WHERE e.id = ?", [encounter_id])
    return rows[0]["priority_score"] if rows else 0


# ---- worklist ----------------------------------------------------------------------------------------

def _filtered(conn: sqlite3.Connection, actor: Mapping[str, Any], filters: Mapping[str, Any]) -> list[dict[str, Any]]:
    items = base_rows(conn, " WHERE " + records.WORKLIST_SCOPE + " AND e.current_assessment_id IS NOT NULL",
                      [records.window_start()])
    tiers = set(filters.get("tiers") or [])
    departments = set(filters.get("departments") or [])
    plan_statuses = set(filters.get("plan_statuses") or [])
    stage, review = filters.get("stage"), filters.get("review")
    coordinator = filters.get("coordinator_id")
    needle = (filters.get("q") or "").strip().lower()
    coordinator_id: int | None = None
    if coordinator == "me":
        coordinator_id = actor["id"]
    elif coordinator not in (None, "", "none"):
        try:
            coordinator_id = int(coordinator)
        except ValueError as exc:
            raise BadRequest("coordinator_id must be a user id, 'none' or 'me'") from exc
    if stage not in (None, "", "pre_discharge", "post_discharge"):
        raise BadRequest("stage must be pre_discharge or post_discharge")
    if review not in (None, "", "pending", "reviewed"):
        raise BadRequest("review must be pending or reviewed")

    result = []
    for item in items:
        if tiers and item["effective_tier"] not in tiers:
            continue
        if departments and item["department"] not in departments:
            continue
        if stage == "pre_discharge" and item["status"] != "inpatient":
            continue
        if stage == "post_discharge" and item["status"] != "discharged":
            continue
        if coordinator == "none" and item["coordinator_id"] is not None:
            continue
        if coordinator_id is not None and item["coordinator_id"] != coordinator_id:
            continue
        if review == "pending" and item["pending_reviews"] == 0:
            continue
        if review == "reviewed" and (
            item["pending_reviews"] > 0
            or not (item["risk_review_status"] in ("confirmed", "overridden", "dismissed")
                    or item["plan_status"] in ("approved", "modified", "rejected"))
        ):
            continue
        if plan_statuses and item["plan_status"] not in plan_statuses:
            continue
        if filters.get("overdue_only") and not item["overdue_tasks"]:
            continue
        if needle and needle not in f"{item['first_name']} {item['last_name']} {item['mrn']} {item['primary_diagnosis']} {item['diag_1'] or ''}".lower():
            continue
        result.append(item)

    sort = filters.get("sort") or "priority"
    descending = (filters.get("order") or ("asc" if sort in ("name", "next_task_due", "discharge_date") else "desc")).lower() != "asc"
    if sort == "risk":
        result.sort(key=lambda item: (item["risk_probability"] or 0.0, item["encounter_id"]), reverse=descending)
    elif sort == "name":
        result.sort(key=lambda item: (item["last_name"].lower(), item["first_name"].lower()), reverse=descending)
    elif sort == "discharge_date":
        result.sort(key=lambda item: item["discharge_date"] or item["expected_discharge_date"] or "9999", reverse=descending)
    elif sort == "next_task_due":
        with_due = sorted((item for item in result if item["next_task_due"]),
                          key=lambda item: item["next_task_due"], reverse=descending)
        result = with_due + [item for item in result if not item["next_task_due"]]
    else:
        result.sort(key=lambda item: (item["priority_score"], item["risk_probability"] or 0.0, -item["encounter_id"]),
                    reverse=descending)
    return result


def _summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    by_tier = {tier: 0 for tier in RISK_TIERS}
    for item in items:
        if item["effective_tier"] in by_tier:
            by_tier[item["effective_tier"]] += 1
    return {
        "total": len(items), "by_tier": by_tier,
        "pre_discharge": sum(1 for item in items if item["status"] == "inpatient"),
        "post_discharge": sum(1 for item in items if item["status"] == "discharged"),
        "pending_review": sum(1 for item in items if item["pending_reviews"] > 0),
        "unassigned": sum(1 for item in items if item["coordinator_id"] is None),
        "overdue_tasks": sum(int(item["overdue_tasks"] or 0) for item in items),
    }


def _top_drivers(conn: sqlite3.Connection, assessment_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    result: dict[int, list[dict[str, Any]]] = {assessment_id: [] for assessment_id in assessment_ids}
    if not assessment_ids:
        return result
    rows = conn.execute(
        "SELECT assessment_id, feature, label, value, direction, contribution_pct FROM risk_drivers"
        f" WHERE direction = 'increases' AND assessment_id IN ({','.join('?' for _ in assessment_ids)})"
        " ORDER BY assessment_id, rank",
        assessment_ids,
    ).fetchall()
    for row in rows:
        bucket = result[row["assessment_id"]]
        if len(bucket) < 3:
            bucket.append({"feature": row["feature"], "label": row["label"], "value": row["value"],
                           "direction": row["direction"], "contribution_pct": row["contribution_pct"]})
    return result


def _suggested(conn: sqlite3.Connection, plan_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    result: dict[int, list[dict[str, Any]]] = {plan_id: [] for plan_id in plan_ids}
    if not plan_ids:
        return result
    rows = conn.execute(
        "SELECT id, plan_id, type, title, priority, status, owner_role FROM interventions"
        f" WHERE plan_id IN ({','.join('?' for _ in plan_ids)}) AND status NOT IN ('rejected','cancelled')"
        " ORDER BY plan_id, CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 ELSE 2 END, due_in_days, id",
        plan_ids,
    ).fetchall()
    for row in rows:
        bucket = result[row["plan_id"]]
        if len(bucket) < 4:
            bucket.append({"id": row["id"], "type": row["type"], "title": row["title"], "priority": row["priority"],
                           "status": row["status"], "owner_role": row["owner_role"]})
    return result


def _to_items(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    drivers = _top_drivers(conn, [row["current_assessment_id"] for row in rows])
    suggested = _suggested(conn, [row["plan_id"] for row in rows if row["plan_id"]])
    items = []
    for row in rows:
        items.append({
            "encounter_id": row["encounter_id"], "patient_id": row["patient_id"], "mrn": row["mrn"],
            "name": records.full_name(row), "age": row["age"], "gender": row["gender"],
            "department": row["department"],
            "stage": "pre_discharge" if row["status"] == "inpatient" else "post_discharge", "status": row["status"],
            "admit_date": row["admit_date"], "expected_discharge_date": row["expected_discharge_date"],
            "discharge_date": row["discharge_date"], "days_to_discharge": row["days_to_discharge"],
            "days_since_discharge": row["days_since_discharge"],
            "followup_window_ends": records.followup_window_ends(row["discharge_date"]),
            "primary_diagnosis": row["primary_diagnosis"], "risk": records.risk_brief(row),
            "top_drivers": drivers.get(row["current_assessment_id"], []),
            "suggested_interventions": suggested.get(row["plan_id"], []) if row["plan_id"] else [],
            "plan_id": row["plan_id"], "plan_status": row["plan_status"], "plan_source": row["plan_source"],
            "pending_reviews": row["pending_reviews"], "open_tasks": row["open_tasks"],
            "overdue_tasks": int(row["overdue_tasks"] or 0), "next_task_due": row["next_task_due"],
            "coordinator": users.ref(conn, row["coordinator_id"]), "priority_score": row["priority_score"],
            "priority_reasons": row["priority_reasons"],
        })
    return items


def get_worklist(conn: sqlite3.Connection, actor: Mapping[str, Any], filters: Mapping[str, Any],
                 page: int, page_size: int) -> dict[str, Any]:
    rows = _filtered(conn, actor, filters)
    start = (page - 1) * page_size
    result = util.page_envelope(_to_items(conn, rows[start:start + page_size]), len(rows), page, page_size)
    result["summary"] = _summary(rows)
    return result


def export_csv(conn: sqlite3.Connection, actor: Mapping[str, Any], filters: Mapping[str, Any]) -> str:
    items = _to_items(conn, _filtered(conn, actor, filters))
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([
        "priority_score", "mrn", "name", "age", "gender", "department", "stage", "admit_date",
        "expected_discharge_date", "discharge_date", "primary_diagnosis", "risk_score_pct", "risk_percentile",
        "model_tier", "effective_tier", "risk_review_status", "top_drivers", "suggested_interventions",
        "plan_status", "pending_reviews", "open_tasks", "overdue_tasks", "next_task_due", "coordinator",
        "priority_reasons",
    ])
    for item in items:
        risk = item["risk"] or {}
        writer.writerow([
            item["priority_score"], item["mrn"], item["name"], item["age"], item["gender"], item["department"],
            item["stage"], item["admit_date"], item["expected_discharge_date"] or "", item["discharge_date"] or "",
            item["primary_diagnosis"], risk.get("risk_score", ""), risk.get("percentile", ""), risk.get("tier", ""),
            risk.get("effective_tier", ""), risk.get("review_status", ""),
            "; ".join(f"{driver['label']}: {driver['value']}" for driver in item["top_drivers"]),
            "; ".join(intervention["title"] for intervention in item["suggested_interventions"]),
            item["plan_status"] or "", item["pending_reviews"], item["open_tasks"], item["overdue_tasks"],
            item["next_task_due"] or "", item["coordinator"]["name"] if item["coordinator"] else "",
            "; ".join(item["priority_reasons"]),
        ])
    return buffer.getvalue()


# ---- assignment ------------------------------------------------------------------------------------------

def assign(conn: sqlite3.Connection, actor: Mapping[str, Any], encounter_ids: list[int], coordinator_id: int | None) -> dict[str, Any]:
    coordinator = None
    if coordinator_id is not None:
        coordinator = users.directory(conn).get(coordinator_id)
        if coordinator is None:
            raise ValidationFailed({"coordinator_id": f"user {coordinator_id} does not exist"})
        if coordinator["role"] != "coordinator":
            raise ValidationFailed({"coordinator_id": f"{coordinator['name']} is not a care coordinator"})
    if not encounter_ids:
        raise ValidationFailed({"encounter_ids": "must contain at least one encounter id"})
    updated = 0
    for encounter_id in dict.fromkeys(encounter_ids):
        row = conn.execute("SELECT id, patient_id, coordinator_id FROM encounters WHERE id = ?", (encounter_id,)).fetchone()
        if row is None:
            raise NotFound(f"Encounter {encounter_id} not found")
        if row["coordinator_id"] == coordinator_id:
            continue
        set_coordinator(conn, actor, row, coordinator_id)
        updated += 1
    return {"updated": updated, "coordinator": users.ref(conn, coordinator_id)}


def set_coordinator(conn: sqlite3.Connection, actor: Mapping[str, Any] | None, encounter: Mapping[str, Any],
                    coordinator_id: int | None) -> None:
    stamp = util.now_iso()
    conn.execute("UPDATE encounters SET coordinator_id = ?, updated_at = ? WHERE id = ?",
                 (coordinator_id, stamp, encounter["id"]))
    # Open coordinator-owned tasks follow the patient to the new coordinator.
    conn.execute(
        "UPDATE followup_tasks SET assigned_to = ?, updated_at = ? WHERE encounter_id = ? AND owner_role = 'coordinator'"
        " AND status IN ('pending','in_progress')",
        (coordinator_id, stamp, encounter["id"]),
    )
    before = users.ref(conn, encounter["coordinator_id"])
    after = users.ref(conn, coordinator_id)
    audit.log(conn, actor, "encounter.assigned", "encounter", encounter["id"],
              f"Coordinator {'assigned: ' + after['name'] if after else 'unassigned'}"
              + (f" (was {before['name']})" if before else ""),
              encounter_id=encounter["id"], patient_id=encounter["patient_id"],
              details={"before": {"coordinator_id": encounter["coordinator_id"]},
                       "after": {"coordinator_id": coordinator_id}})
