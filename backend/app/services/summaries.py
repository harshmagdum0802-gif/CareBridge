"""Plain-language discharge summaries (state machine: ARCHITECTURE section 7.3).

Generated text is always a draft; only a clinician review (reviews service) can approve it.
"""
from __future__ import annotations

import sqlite3
from typing import Any, Mapping

from app.contracts import LANGUAGES
from app.services import ai_adapter, audit, records, users, util
from app.services.context import build_patient_context
from app.services.errors import Conflict, NotFound, ValidationFailed

SECTION_KEYS = ("why_in_hospital", "what_we_did", "medications", "self_care", "warning_signs", "appointments", "contacts")
READING_LEVELS = ("simple", "standard")


def summary_dict(conn: sqlite3.Connection, row: Mapping[str, Any]) -> dict[str, Any]:
    content = util.loads(row["content_json"], {})
    content["plain_text"] = row["plain_text"]
    return {
        "id": row["id"], "encounter_id": row["encounter_id"], "language": row["language"], "version": row["version"],
        "is_current": bool(row["is_current"]), "status": row["status"], "edited": bool(row["edited"]),
        "content": content, "agent_run_id": row["agent_run_id"], "created_by": users.ref(conn, row["created_by"]),
        "created_at": row["created_at"], "reviewed_by": users.ref(conn, row["reviewed_by"]),
        "reviewed_at": row["reviewed_at"], "review_notes": row["review_notes"],
    }


def get_row(conn: sqlite3.Connection, summary_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM discharge_summaries WHERE id = ?", (summary_id,)).fetchone()
    if row is None:
        raise NotFound(f"Discharge summary {summary_id} not found")
    return row


def get(conn: sqlite3.Connection, summary_id: int) -> dict[str, Any]:
    return summary_dict(conn, get_row(conn, summary_id))


def for_encounter(
    conn: sqlite3.Connection, encounter_id: int, language: str | None = None, include_history: bool = False,
    statuses: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    where = util.Where().add("encounter_id = ?", encounter_id)
    if language:
        where.add("language = ?", language)
    if not include_history:
        where.add("is_current = 1")
    where.add_in("status", statuses or ())
    rows = conn.execute(
        "SELECT * FROM discharge_summaries" + where.sql + " ORDER BY language, version DESC", where.params
    ).fetchall()
    return [summary_dict(conn, row) for row in rows]


def store_draft(
    conn: sqlite3.Connection, actor: Mapping[str, Any] | None, encounter: Mapping[str, Any], draft: Mapping[str, Any], *,
    agent_run_id: int | None = None,
) -> int:
    """Persist a DischargeSummaryDraft as a new draft version; the previous version in the same
    language becomes superseded."""
    language = str(draft.get("language") or "en")
    stamp = util.now_iso()
    last = conn.execute(
        "SELECT MAX(version) FROM discharge_summaries WHERE encounter_id = ? AND language = ?",
        (encounter["id"], language),
    ).fetchone()[0]
    conn.execute(
        "UPDATE discharge_summaries SET is_current = 0, status = CASE WHEN status IN ('draft','approved')"
        " THEN 'superseded' ELSE status END WHERE encounter_id = ? AND language = ? AND is_current = 1",
        (encounter["id"], language),
    )
    cursor = conn.execute(
        "INSERT INTO discharge_summaries (encounter_id, language, version, is_current, status, content_json,"
        " plain_text, edited, mode, model, translation_method, agent_run_id, created_by, created_at)"
        " VALUES (?,?,?,1,'draft',?,?,0,?,?,?,?,?,?)",
        (encounter["id"], language, (last or 0) + 1, util.dumps(draft), str(draft.get("plain_text") or ""),
         draft.get("mode") or "offline", draft.get("model"), draft.get("translation_method") or "none",
         agent_run_id, actor.get("id") if actor else None, stamp),
    )
    summary_id = int(cursor.lastrowid or 0)
    engine = f"live LLM ({draft.get('model')})" if draft.get("mode") == "live" else "offline engine"
    audit.log(conn, actor, "summary.generated", "discharge_summary", summary_id,
              f"Discharge summary drafted in {LANGUAGES.get(language, language)} (v{(last or 0) + 1}, {engine});"
              " awaiting clinician review",
              encounter_id=encounter["id"], patient_id=encounter["patient_id"],
              details={"language": language, "mode": draft.get("mode"), "model": draft.get("model"),
                       "translation_method": draft.get("translation_method"), "agent_run_id": agent_run_id})
    return summary_id


def generate(
    conn: sqlite3.Connection, actor: Mapping[str, Any], encounter_id: int, language: str | None,
    reading_level: str | None, force_offline: bool = False,
) -> dict[str, Any]:
    encounter = records.get_encounter_row(conn, encounter_id)
    records.require_active(encounter, "draft a discharge summary")
    patient = records.get_patient_row(conn, encounter["patient_id"])
    language = language or patient["preferred_language"]
    if language not in LANGUAGES:
        raise ValidationFailed({"language": f"must be one of {', '.join(LANGUAGES)}"})
    reading_level = reading_level or "simple"
    if reading_level not in READING_LEVELS:
        raise ValidationFailed({"reading_level": "must be simple or standard"})
    try:
        context = build_patient_context(encounter_id, conn)
    except LookupError as exc:
        raise Conflict(str(exc)) from exc
    draft = ai_adapter.generate_discharge_summary(context, language, reading_level=reading_level,
                                                  force_offline=force_offline)
    return get(conn, store_draft(conn, actor, encounter, draft))


def _apply_edits(content: dict[str, Any], changes: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    errors: dict[str, str] = {}
    if changes.get("title") is not None:
        content["title"] = str(changes["title"])
    if changes.get("greeting") is not None:
        content["greeting"] = str(changes["greeting"])
    if changes.get("sections") is not None:
        by_key = {section.get("key"): dict(section) for section in content.get("sections", [])}
        for index, section in enumerate(changes["sections"]):
            key = section.get("key")
            if key not in SECTION_KEYS:
                errors[f"{prefix}sections.{index}.key"] = f"must be one of {', '.join(SECTION_KEYS)}"
                continue
            previous = by_key.get(key, {"key": key, "heading": "", "body": "", "items": []})
            by_key[key] = {
                "key": key, "heading": str(section.get("heading") or previous.get("heading") or ""),
                "body": str(section.get("body") if section.get("body") is not None else previous.get("body") or ""),
                "items": [str(item) for item in (section.get("items") if section.get("items") is not None
                                                 else previous.get("items") or [])],
            }
        content["sections"] = [by_key[key] for key in SECTION_KEYS if key in by_key]
        warning = by_key.get("warning_signs")
        if warning is not None:
            content["warning_signs"] = list(warning["items"])
    if changes.get("medications") is not None:
        medications = []
        for index, medication in enumerate(changes["medications"]):
            if not str(medication.get("name") or "").strip():
                errors[f"{prefix}medications.{index}.name"] = "is required"
                continue
            medications.append({"name": str(medication["name"]), "instruction": str(medication.get("instruction") or ""),
                                "status": medication.get("status") or "Steady"})
        content["medications"] = medications
    if errors:
        raise ValidationFailed(errors)
    content["plain_text"] = ai_adapter.rebuild_plain_text(content)
    return content


def edit(
    conn: sqlite3.Connection, actor: Mapping[str, Any], summary_id: int, changes: Mapping[str, Any], *,
    prefix: str = "", write_audit: bool = True,
) -> None:
    row = get_row(conn, summary_id)
    if row["status"] != "draft":
        raise Conflict(f"Only a draft summary can be edited (this one is {row['status']})")
    content = _apply_edits(util.loads(row["content_json"], {}), changes, prefix)
    conn.execute(
        "UPDATE discharge_summaries SET content_json = ?, plain_text = ?, edited = 1 WHERE id = ?",
        (util.dumps(content), content["plain_text"], summary_id),
    )
    if write_audit:
        encounter = records.get_encounter_row(conn, row["encounter_id"])
        changed = [key for key in ("title", "greeting", "sections", "medications") if changes.get(key) is not None]
        audit.log(conn, actor, "summary.edited", "discharge_summary", summary_id,
                  f"Discharge summary ({LANGUAGES.get(row['language'], row['language'])}) edited: {', '.join(changed) or 'no change'}",
                  encounter_id=row["encounter_id"], patient_id=encounter["patient_id"], details={"changed": changed})


def patch(conn: sqlite3.Connection, actor: Mapping[str, Any], summary_id: int, changes: Mapping[str, Any]) -> dict[str, Any]:
    edit(conn, actor, summary_id, changes)
    return get(conn, summary_id)


def set_review(conn: sqlite3.Connection, actor: Mapping[str, Any], summary_id: int, status: str, notes: str | None) -> None:
    conn.execute(
        "UPDATE discharge_summaries SET status = ?, reviewed_by = ?, reviewed_at = ?, review_notes = ? WHERE id = ?",
        (status, actor["id"], util.now_iso(), notes, summary_id),
    )


def has_approved(conn: sqlite3.Connection, encounter_id: int, language: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM discharge_summaries WHERE encounter_id = ? AND language = ? AND status = 'approved'"
        " AND is_current = 1 LIMIT 1",
        (encounter_id, language),
    ).fetchone()
    return row is not None


def printable_text(conn: sqlite3.Connection, summary_id: int) -> tuple[str, str]:
    """(filename, text). Drafts are watermarked so an unreviewed document is never mistaken for final."""
    row = get_row(conn, summary_id)
    text = row["plain_text"]
    if row["status"] != "approved":
        banner = f"*** {row['status'].upper()} - NOT REVIEWED BY A CLINICIAN - DO NOT GIVE TO THE PATIENT ***"
        text = f"{banner}\n\n{text}\n\n{banner}\n"
    return f"discharge_summary_{row['encounter_id']}_{row['language']}_v{row['version']}.txt", text
