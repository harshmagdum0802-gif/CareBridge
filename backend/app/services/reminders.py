"""Reminder messages with a SIMULATED provider (state machine: ARCHITECTURE section 7.5).

Nothing ever leaves the machine. Sending is always a human action; automation only drafts.
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import timedelta
from typing import Any, Mapping

from app.contracts import LANGUAGES
from app.services import ai_adapter, audit, records, summaries, users, util
from app.services.context import build_patient_context
from app.services.errors import Conflict, NotFound, ValidationFailed

CHANNELS = ("sms", "whatsapp", "email")
PURPOSES: dict[str, str] = {
    "appointment_reminder": "Appointment reminder",
    "medication_reminder": "Medication reminder",
    "followup_call_notice": "Follow-up call notice",
    "missed_followup": "Missed follow-up",
    "wellness_check": "Wellness check",
    "discharge_instructions": "Discharge instructions",
}
RUN_DUE_LIMIT = 60

REMINDER_SELECT = (
    "SELECT r.*, p.first_name, p.last_name, p.mrn, t.title AS task_title FROM reminders r"
    " JOIN patients p ON p.id = r.patient_id LEFT JOIN followup_tasks t ON t.id = r.task_id"
)


def reminder_dict(conn: sqlite3.Connection, row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"], "encounter_id": row["encounter_id"], "patient_id": row["patient_id"],
        "patient_name": records.full_name(row), "mrn": row["mrn"], "task_id": row["task_id"],
        "task_title": row["task_title"], "channel": row["channel"], "purpose": row["purpose"],
        "language": row["language"], "recipient": row["recipient"], "subject": row["subject"], "body": row["body"],
        "status": row["status"], "scheduled_for": row["scheduled_for"], "sent_at": row["sent_at"],
        "sent_by": users.ref(conn, row["sent_by"]), "delivery_status": row["delivery_status"],
        "provider_message_id": row["provider_message_id"], "auto_generated": bool(row["auto_generated"]),
        "mode": row["mode"], "model": row["model"], "created_by": users.ref(conn, row["created_by"]),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def get_row(conn: sqlite3.Connection, reminder_id: int) -> sqlite3.Row:
    row = conn.execute(REMINDER_SELECT + " WHERE r.id = ?", (reminder_id,)).fetchone()
    if row is None:
        raise NotFound(f"Reminder {reminder_id} not found")
    return row


def get(conn: sqlite3.Connection, reminder_id: int) -> dict[str, Any]:
    return reminder_dict(conn, get_row(conn, reminder_id))


def for_encounter(conn: sqlite3.Connection, encounter_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(REMINDER_SELECT + " WHERE r.encounter_id = ? ORDER BY r.created_at DESC, r.id DESC",
                        (encounter_id,)).fetchall()
    return [reminder_dict(conn, row) for row in rows]


def list_reminders(
    conn: sqlite3.Connection, *, encounter_id: int | None = None, statuses: list[str] | None = None,
    channels: list[str] | None = None, purpose: str | None = None, language: str | None = None,
    auto_generated: bool | None = None, q: str | None = None, page: int = 1, page_size: int = 25,
) -> dict[str, Any]:
    where = util.Where()
    if encounter_id is not None:
        where.add("r.encounter_id = ?", encounter_id)
    where.add_in("r.status", statuses or [])
    where.add_in("r.channel", channels or [])
    if purpose:
        where.add("r.purpose = ?", purpose)
    if language:
        where.add("r.language = ?", language)
    if auto_generated is not None:
        where.add("r.auto_generated = ?", int(auto_generated))
    where.add_like(["p.first_name || ' ' || p.last_name", "p.mrn", "r.body", "r.recipient"], q)
    total = conn.execute(
        "SELECT COUNT(*) FROM reminders r JOIN patients p ON p.id = r.patient_id" + where.sql, where.params
    ).fetchone()[0]
    rows = conn.execute(
        REMINDER_SELECT + where.sql + " ORDER BY r.created_at DESC, r.id DESC LIMIT ? OFFSET ?",
        [*where.params, page_size, (page - 1) * page_size],
    ).fetchall()
    return util.page_envelope([reminder_dict(conn, row) for row in rows], total, page, page_size)


# ---- drafting ----------------------------------------------------------------------------------------

def store_draft(
    conn: sqlite3.Connection, actor: Mapping[str, Any] | None, encounter: Mapping[str, Any],
    patient: Mapping[str, Any], draft: Mapping[str, Any], *, task_id: int | None = None,
    auto_generated: bool = False,
) -> int:
    channel = str(draft["channel"])
    recipient = patient["email"] if channel == "email" else patient["phone"]
    scheduled_for = None
    offset = draft.get("send_offset_days")
    if offset is not None and encounter["discharge_date"]:
        candidate = f"{util.add_days(encounter['discharge_date'], int(offset))}T09:00:00Z"
        if candidate > util.now_iso():
            scheduled_for = candidate          # a suggestion: the reminder stays a draft until a human acts
    stamp = util.now_iso()
    cursor = conn.execute(
        "INSERT INTO reminders (encounter_id, patient_id, task_id, channel, purpose, language, recipient, subject,"
        " body, status, scheduled_for, auto_generated, mode, model, created_by, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?,?,?)",
        (encounter["id"], encounter["patient_id"], task_id, channel, draft["purpose"], draft.get("language") or "en",
         recipient, draft.get("subject"), draft["body"], scheduled_for, int(auto_generated),
         draft.get("mode") or "offline", draft.get("model"), actor.get("id") if actor else None, stamp, stamp),
    )
    reminder_id = int(cursor.lastrowid or 0)
    audit.log(conn, actor, "reminder.generated", "reminder", reminder_id,
              f"{PURPOSES.get(str(draft['purpose']), draft['purpose'])} drafted for {channel.upper() if channel == 'sms' else channel}"
              f" in {LANGUAGES.get(str(draft.get('language')), 'English')}"
              + (" (automatic draft)" if auto_generated else ""),
              encounter_id=encounter["id"], patient_id=encounter["patient_id"],
              details={"channel": channel, "purpose": draft["purpose"], "language": draft.get("language"),
                       "mode": draft.get("mode"), "task_id": task_id, "auto_generated": auto_generated})
    return reminder_id


def generate(
    conn: sqlite3.Connection, actor: Mapping[str, Any] | None, data: Mapping[str, Any], *,
    auto_generated: bool = False, context: Mapping[str, Any] | None = None,
) -> int:
    encounter = records.get_encounter_row(conn, int(data["encounter_id"]))
    records.require_active(encounter, "draft a reminder")
    patient = records.get_patient_row(conn, encounter["patient_id"])
    channel, purpose = data["channel"], data["purpose"]
    errors: dict[str, str] = {}
    if channel not in CHANNELS:
        errors["channel"] = f"must be one of {', '.join(CHANNELS)}"
    if purpose not in PURPOSES:
        errors["purpose"] = f"must be one of {', '.join(PURPOSES)}"
    language = data.get("language") or patient["preferred_language"]
    if language not in LANGUAGES:
        errors["language"] = f"must be one of {', '.join(LANGUAGES)}"
    task = None
    task_id = data.get("task_id")
    if task_id is not None:
        task = conn.execute(
            "SELECT id, type, title, due_at, status, outcome, encounter_id FROM followup_tasks WHERE id = ?", (task_id,)
        ).fetchone()
        if task is None or task["encounter_id"] != encounter["id"]:
            errors["task_id"] = "task does not belong to this encounter"
    if errors:
        raise ValidationFailed(errors)
    if purpose == "discharge_instructions" and not summaries.has_approved(conn, encounter["id"], language):
        raise Conflict(
            f"Discharge instructions can only be sent once a clinician has approved the {LANGUAGES[language]} "
            "discharge summary"
        )
    if context is None:
        try:
            context = build_patient_context(encounter["id"], conn)
        except LookupError as exc:
            raise Conflict(str(exc)) from exc
    context_task = ({key: task[key] for key in ("id", "type", "title", "due_at", "status", "outcome")}
                    if task is not None else None)
    draft = ai_adapter.generate_reminder(context, channel=channel, purpose=purpose, language=language, task=context_task)
    return store_draft(conn, actor, encounter, patient, draft, task_id=task_id, auto_generated=auto_generated)


# ---- edit and send --------------------------------------------------------------------------------------

def patch(conn: sqlite3.Connection, actor: Mapping[str, Any], reminder_id: int, changes: Mapping[str, Any]) -> dict[str, Any]:
    row = get_row(conn, reminder_id)
    if row["status"] not in ("draft", "scheduled"):
        raise Conflict(f"A {row['status']} reminder can no longer be changed")
    updates: dict[str, Any] = {}
    if "subject" in changes:
        updates["subject"] = changes["subject"]
    if changes.get("body") is not None:
        if not str(changes["body"]).strip():
            raise ValidationFailed({"body": "must not be empty"})
        updates["body"] = str(changes["body"])
    if "scheduled_for" in changes:
        if changes["scheduled_for"] is None:
            updates.update(scheduled_for=None, status="draft")
        else:
            try:
                updates.update(scheduled_for=util.iso(util.parse_iso(str(changes["scheduled_for"]))), status="scheduled")
            except ValueError as exc:
                raise ValidationFailed({"scheduled_for": "must be an ISO-8601 datetime"}) from exc
    if changes.get("status") is not None:
        if changes["status"] != "cancelled":
            raise ValidationFailed({"status": "only 'cancelled' is accepted"})
        updates["status"] = "cancelled"
    if not updates:
        return reminder_dict(conn, row)
    updates["updated_at"] = util.now_iso()
    assignments = ", ".join(f"{column} = ?" for column in updates)      # column names are code constants
    conn.execute(f"UPDATE reminders SET {assignments} WHERE id = ?", [*updates.values(), reminder_id])
    changed = [key for key in updates if key != "updated_at"]
    audit.log(conn, actor, "reminder.updated", "reminder", reminder_id,
              f"Reminder {'cancelled' if updates.get('status') == 'cancelled' else 'edited'} ({', '.join(changed)})",
              encounter_id=row["encounter_id"], patient_id=row["patient_id"],
              details={"before": {"status": row["status"], "scheduled_for": row["scheduled_for"]},
                       "after": {key: updates[key] for key in changed if key != "body"}})
    return get(conn, reminder_id)


def send(conn: sqlite3.Connection, actor: Mapping[str, Any], reminder_id: int) -> dict[str, Any]:
    """Simulated delivery. Always attributed to the human who pressed send."""
    row = get_row(conn, reminder_id)
    if row["status"] not in ("draft", "scheduled"):
        raise Conflict(f"Reminder is already {row['status']}")
    if row["purpose"] == "discharge_instructions" and not summaries.has_approved(conn, row["encounter_id"], row["language"]):
        raise Conflict("The discharge summary in this language is not approved by a clinician")
    stamp = util.now_iso()
    provider_id = f"SIM-{uuid.uuid4().hex[:8]}"
    conn.execute(
        "UPDATE reminders SET status = 'sent', sent_at = ?, sent_by = ?, delivery_status = 'simulated_delivered',"
        " provider_message_id = ?, updated_at = ? WHERE id = ?",
        (stamp, actor["id"], provider_id, stamp, reminder_id),
    )
    audit.log(conn, actor, "reminder.sent", "reminder", reminder_id,
              f"{PURPOSES.get(row['purpose'], row['purpose'])} sent by {row['channel']} to {row['recipient']}"
              " (simulated delivery, nothing left the machine)",
              encounter_id=row["encounter_id"], patient_id=row["patient_id"],
              details={"provider_message_id": provider_id, "delivery_status": "simulated_delivered",
                       "channel": row["channel"], "language": row["language"]})
    return get(conn, reminder_id)


# ---- automation: drafts only -----------------------------------------------------------------------------

def _purpose_for_task(task: Mapping[str, Any], now_text: str) -> str:
    if task["due_at"] < now_text:
        return "missed_followup"
    if task["type"] in ("medication_review_call", "medication_reconciliation"):
        return "medication_reminder"
    if task["channel"] == "phone":
        return "followup_call_notice"
    return "appointment_reminder"


def run_due(conn: sqlite3.Connection, actor: Mapping[str, Any], within_hours: int = 48) -> dict[str, Any]:
    """Draft reminders for open patient-facing tasks that are overdue or due within the window and
    have no reminder yet. Drafts only: a human still has to press send."""
    now_text = util.now_iso()
    horizon = util.iso(util.now() + timedelta(hours=within_hours))
    floor = util.iso(util.now() - timedelta(days=7))
    tasks = conn.execute(
        "SELECT t.id, t.encounter_id, t.patient_id, t.type, t.title, t.due_at, t.status, t.outcome, t.channel,"
        " (SELECT COUNT(*) FROM reminders r WHERE r.task_id = t.id AND r.status != 'cancelled') AS reminder_count"
        " FROM followup_tasks t JOIN encounters e ON e.id = t.encounter_id"
        " WHERE t.status IN ('pending','in_progress') AND t.channel IN ('phone','in_person','video')"
        " AND e.status = 'discharged' AND t.due_at <= ? AND t.due_at >= ? ORDER BY t.due_at",
        (horizon, floor),
    ).fetchall()
    created: list[int] = []
    skipped = 0
    for task in tasks:
        if task["reminder_count"]:
            skipped += 1
            continue
        if len(created) >= RUN_DUE_LIMIT:
            break
        channel = "whatsapp" if task["patient_id"] % 3 == 0 else "sms"
        created.append(generate(conn, actor, {
            "encounter_id": task["encounter_id"], "channel": channel,
            "purpose": _purpose_for_task(task, now_text), "task_id": task["id"],
        }, auto_generated=True))
    return {"generated": len(created), "skipped": skipped, "reminders": [get(conn, reminder_id) for reminder_id in created]}


def stats(conn: sqlite3.Connection) -> dict[str, Any]:
    week_ago = util.iso(util.now() - timedelta(days=7))
    row = conn.execute(
        "SELECT SUM(CASE WHEN status = 'draft' THEN 1 ELSE 0 END) AS drafts,"
        " SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END) AS scheduled,"
        " SUM(CASE WHEN status = 'sent' AND sent_at >= ? THEN 1 ELSE 0 END) AS sent_7d,"
        " SUM(CASE WHEN status = 'sent' THEN 1 ELSE 0 END) AS sent_total FROM reminders",
        (week_ago,),
    ).fetchone()
    by_channel = {channel: 0 for channel in CHANNELS}
    for item in conn.execute("SELECT channel, COUNT(*) AS n FROM reminders WHERE status != 'cancelled' GROUP BY channel"):
        if item["channel"] in by_channel:
            by_channel[item["channel"]] = item["n"]
    by_language = {language: 0 for language in LANGUAGES}
    for item in conn.execute("SELECT language, COUNT(*) AS n FROM reminders WHERE status != 'cancelled' GROUP BY language"):
        if item["language"] in by_language:
            by_language[item["language"]] = item["n"]
    return {"drafts": row["drafts"] or 0, "scheduled": row["scheduled"] or 0, "sent_7d": row["sent_7d"] or 0,
            "sent_total": row["sent_total"] or 0, "by_channel": by_channel, "by_language": by_language}
