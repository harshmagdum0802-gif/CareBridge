"""Care assistant chat: retrieval-augmented answers with citations, optional patient scope."""
from __future__ import annotations

import sqlite3
import uuid
from typing import Any, Mapping

from app.services import ai_adapter, records, util
from app.services.context import build_patient_context
from app.services.errors import NotFound, ValidationFailed

HISTORY_TURNS = 10


def _message_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"], "role": row["role"], "content": row["content"],
        "citations": util.loads(row["citations_json"], []), "mode": row["mode"], "model": row["model"],
        "grounded": None if row["grounded"] is None else bool(row["grounded"]), "created_at": row["created_at"],
    }


def _insert_message(conn: sqlite3.Connection, session_id: str, role: str, content: str, *,
                    citations: list[dict[str, Any]] | None = None, mode: str | None = None,
                    model: str | None = None, grounded: bool | None = None) -> dict[str, Any]:
    cursor = conn.execute(
        "INSERT INTO chat_messages (session_id, role, content, citations_json, mode, model, grounded, created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (session_id, role, content, util.dumps(citations or []), mode, model,
         None if grounded is None else int(grounded), util.now_iso()),
    )
    return _message_dict(conn.execute("SELECT * FROM chat_messages WHERE id = ?", (cursor.lastrowid,)).fetchone())


def _context(conn: sqlite3.Connection, encounter_id: int | None) -> dict[str, Any] | None:
    if encounter_id is None:
        return None
    records.get_encounter_row(conn, encounter_id)          # 404 for an unknown encounter
    try:
        return dict(build_patient_context(encounter_id, conn))
    except LookupError:
        return None


def send(conn: sqlite3.Connection, actor: Mapping[str, Any], message: str, session_id: str | None,
         encounter_id: int | None) -> dict[str, Any]:
    text = (message or "").strip()
    if not text:
        raise ValidationFailed({"message": "must not be empty"})
    if len(text) > 4000:
        raise ValidationFailed({"message": "must be at most 4000 characters"})
    if session_id:
        session = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
        if session is None:
            raise NotFound(f"Chat session {session_id} not found")
        if encounter_id is None:
            encounter_id = session["encounter_id"]
        elif encounter_id != session["encounter_id"]:
            records.get_encounter_row(conn, encounter_id)
            conn.execute("UPDATE chat_sessions SET encounter_id = ? WHERE id = ?", (encounter_id, session_id))
    else:
        if encounter_id is not None:
            records.get_encounter_row(conn, encounter_id)
        session_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO chat_sessions (id, encounter_id, user_id, title, created_at) VALUES (?,?,?,?,?)",
            (session_id, encounter_id, actor.get("id"), text[:80], util.now_iso()),
        )
    previous = conn.execute(
        "SELECT role, content FROM chat_messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
        (session_id, HISTORY_TURNS),
    ).fetchall()
    history = [{"role": row["role"], "content": row["content"]} for row in reversed(previous)]
    context = _context(conn, encounter_id)
    result = ai_adapter.chat(text, history=history, context=context)
    user_message = _insert_message(conn, session_id, "user", text)
    reply = _insert_message(conn, session_id, "assistant", str(result.get("answer") or ""),
                            citations=list(result.get("citations") or []), mode=result.get("mode") or "offline",
                            model=result.get("model"), grounded=bool(result.get("grounded")))
    return {
        "session_id": session_id, "user_message": user_message, "message": reply,
        "used_patient_context": bool(result.get("used_patient_context")),
        "suggested_questions": list(result.get("suggested_questions") or []),
        "duration_ms": int(result.get("duration_ms") or 0),
    }


def get_session(conn: sqlite3.Connection, session_id: str) -> dict[str, Any]:
    session = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
    if session is None:
        raise NotFound(f"Chat session {session_id} not found")
    rows = conn.execute("SELECT * FROM chat_messages WHERE session_id = ? ORDER BY id", (session_id,)).fetchall()
    return {"id": session["id"], "encounter_id": session["encounter_id"], "title": session["title"],
            "created_at": session["created_at"], "messages": [_message_dict(row) for row in rows]}


def suggestions(conn: sqlite3.Connection, encounter_id: int | None) -> list[str]:
    return ai_adapter.chat_suggestions(_context(conn, encounter_id))
