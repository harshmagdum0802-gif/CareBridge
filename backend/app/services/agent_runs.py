"""Multi-agent pipeline runs: worker thread, persisted step trace, SSE event broker.

Flow (ARCHITECTURE section 1): POST creates the run and starts a worker; every agent step is
persisted and published; on completion the result is stored as DRAFTS (plan version, discharge
summary, reminder drafts). Nothing produced here is ever active without a clinician review.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from typing import Any, Iterator, Mapping

from app.contracts import AGENT_ORDER, LANGUAGES
from app.db import database
from app.services import ai_adapter, audit, plans, records, reminders, summaries, users, util
from app.services.context import build_patient_context
from app.services.errors import Conflict, NotFound, ValidationFailed

logger = logging.getLogger("carebridge.agents")

#: Artificial delay per step so the live trace is watchable in offline mode (tests set it to 0).
STEP_DELAY_MS = 450
PING_SECONDS = 15.0
_FINAL_EVENTS = ("run_completed", "run_failed")
_MARKER_ID = re.compile(r"C\d+")


# ---- in-memory event broker (one history per live run) --------------------------------------------------

class RunBroker:
    """Keeps the ordered event history of runs started by this process so any number of SSE
    clients can replay and then follow a run."""

    def __init__(self, keep: int = 40) -> None:
        self._condition = threading.Condition()
        self._events: dict[int, list[tuple[str, Any]]] = {}
        self._order: list[int] = []
        self._keep = keep

    def open(self, run_id: int) -> None:
        with self._condition:
            self._events[run_id] = []
            self._order.append(run_id)
            while len(self._order) > self._keep:
                self._events.pop(self._order.pop(0), None)

    def knows(self, run_id: int) -> bool:
        with self._condition:
            return run_id in self._events

    def publish(self, run_id: int, event: str, data: Any) -> None:
        with self._condition:
            if run_id in self._events:
                self._events[run_id].append((event, data))
                self._condition.notify_all()

    def wait(self, run_id: int, index: int, timeout: float) -> list[tuple[str, Any]] | None:
        """Events from `index` on; blocks up to `timeout` seconds when there are none yet.
        Returns None if the run is no longer tracked."""
        with self._condition:
            history = self._events.get(run_id)
            if history is None:
                return None
            if len(history) <= index:
                self._condition.wait(timeout)
                history = self._events.get(run_id)
                if history is None:
                    return None
            return history[index:]


broker = RunBroker()


# ---- serialisers --------------------------------------------------------------------------------------------

_RUN_SELECT = (
    "SELECT r.*, e.patient_id, p.first_name, p.last_name, p.mrn,"
    " (SELECT COUNT(*) FROM agent_steps s WHERE s.run_id = r.id AND s.status != 'running') AS steps_done,"
    " (SELECT COUNT(*) FROM agent_steps s WHERE s.run_id = r.id) AS steps_seen"
    " FROM agent_runs r JOIN encounters e ON e.id = r.encounter_id JOIN patients p ON p.id = e.patient_id"
)


def summary_dict(conn: sqlite3.Connection, row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"], "encounter_id": row["encounter_id"], "patient_id": row["patient_id"],
        "patient_name": records.full_name(row), "mrn": row["mrn"], "status": row["status"],
        "language": row["language"], "mode": row["mode"], "model": row["model"],
        "force_offline": bool(row["force_offline"]), "critic_verdict": row["critic_verdict"],
        "steps_completed": row["steps_done"], "steps_total": max(len(AGENT_ORDER), row["steps_seen"]),
        "started_by": users.ref(conn, row["started_by"]), "started_at": row["started_at"],
        "completed_at": row["completed_at"], "duration_ms": row["duration_ms"],
    }


def step_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    tokens = None
    if row["input_tokens"] is not None or row["output_tokens"] is not None:
        tokens = {"input_tokens": row["input_tokens"] or 0, "output_tokens": row["output_tokens"] or 0}
    return {
        "index": row["step_index"], "agent": row["agent"], "agent_name": row["agent_name"], "role": row["role"],
        "status": row["status"], "input_summary": row["input_summary"], "output_summary": row["output_summary"],
        "output": util.loads(row["output_json"]), "citations": util.loads(row["citations_json"], []),
        "tools_used": util.loads(row["tools_json"], []), "mode": row["mode"], "model": row["model"],
        "started_at": row["started_at"], "completed_at": row["completed_at"], "duration_ms": row["duration_ms"],
        "tokens": tokens, "error": row["error"],
    }


def _row(conn: sqlite3.Connection, run_id: int) -> sqlite3.Row:
    row = conn.execute(_RUN_SELECT + " WHERE r.id = ?", (run_id,)).fetchone()
    if row is None:
        raise NotFound(f"Agent run {run_id} not found")
    return row


def get_summary(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    return summary_dict(conn, _row(conn, run_id))


def get(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    row = _row(conn, run_id)
    steps = conn.execute("SELECT * FROM agent_steps WHERE run_id = ? ORDER BY step_index", (run_id,)).fetchall()
    result = util.loads(row["result_json"])
    if result is not None:
        result = {"plan_id": row["plan_id"], "discharge_summary_id": row["discharge_summary_id"],
                  "reminder_ids": util.loads(row["reminder_ids_json"], []), **result}
    return {
        **summary_dict(conn, row), "steps": [step_dict(step) for step in steps], "result": result,
        "error": row["error"],
        "usage": {"llm_calls": row["llm_calls"], "input_tokens": row["input_tokens"],
                  "output_tokens": row["output_tokens"]},
    }


def list_runs(conn: sqlite3.Connection, *, encounter_id: int | None = None, status: str | None = None,
              page: int = 1, page_size: int = 25) -> dict[str, Any]:
    where = util.Where()
    if encounter_id is not None:
        where.add("r.encounter_id = ?", encounter_id)
    if status:
        where.add("r.status = ?", status)
    total = conn.execute("SELECT COUNT(*) FROM agent_runs r" + where.sql, where.params).fetchone()[0]
    rows = conn.execute(_RUN_SELECT + where.sql + " ORDER BY r.id DESC LIMIT ? OFFSET ?",
                        [*where.params, page_size, (page - 1) * page_size]).fetchall()
    return util.page_envelope([summary_dict(conn, row) for row in rows], total, page, page_size)


def latest_for_encounter(conn: sqlite3.Connection, encounter_id: int) -> dict[str, Any] | None:
    row = conn.execute(_RUN_SELECT + " WHERE r.encounter_id = ? ORDER BY r.id DESC LIMIT 1", (encounter_id,)).fetchone()
    return summary_dict(conn, row) if row is not None else None


# ---- persistence ----------------------------------------------------------------------------------------------

def upsert_step(conn: sqlite3.Connection, run_id: int, step: Mapping[str, Any]) -> None:
    tokens = step.get("tokens") or {}
    conn.execute(
        "INSERT INTO agent_steps (run_id, step_index, agent, agent_name, role, status, input_summary, output_summary,"
        " output_json, citations_json, tools_json, mode, model, started_at, completed_at, duration_ms, input_tokens,"
        " output_tokens, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(run_id, step_index) DO UPDATE SET agent = excluded.agent, agent_name = excluded.agent_name,"
        " role = excluded.role, status = excluded.status, input_summary = excluded.input_summary,"
        " output_summary = excluded.output_summary, output_json = excluded.output_json,"
        " citations_json = excluded.citations_json, tools_json = excluded.tools_json, mode = excluded.mode,"
        " model = excluded.model, started_at = excluded.started_at, completed_at = excluded.completed_at,"
        " duration_ms = excluded.duration_ms, input_tokens = excluded.input_tokens,"
        " output_tokens = excluded.output_tokens, error = excluded.error",
        (run_id, int(step["index"]), step["agent"], step.get("agent_name") or step["agent"], step.get("role") or "",
         step["status"], step.get("input_summary") or "", step.get("output_summary") or "",
         util.dumps(step["output"]) if step.get("output") is not None else None,
         util.dumps(step.get("citations") or []), util.dumps(step.get("tools_used") or []),
         step.get("mode") or "offline", step.get("model"), step.get("started_at") or util.now_iso(),
         step.get("completed_at"), step.get("duration_ms"),
         tokens.get("input_tokens") if step.get("tokens") else None,
         tokens.get("output_tokens") if step.get("tokens") else None, step.get("error")),
    )


def _plan_citations(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Union of the intervention citations plus the result citations referenced in the plan text."""
    plan = result["plan"]
    union: dict[str, dict[str, Any]] = {}
    for intervention in plan.get("interventions", []):
        for citation in intervention.get("citations") or []:
            union.setdefault(str(citation.get("id")), citation)
    referenced = set(_MARKER_ID.findall(f"{plan.get('rationale', '')} {plan.get('summary', '')}"))
    for citation in result.get("citations") or []:
        if citation.get("id") in referenced:
            union.setdefault(str(citation["id"]), citation)
    return sorted(union.values(), key=lambda item: int(str(item.get("id", "C0"))[1:] or 0)
                  if str(item.get("id", ""))[1:].isdigit() else 0)


def persist_result(conn: sqlite3.Connection, run_id: int, encounter_id: int, result: Mapping[str, Any],
                   actor: Mapping[str, Any] | None) -> None:
    """Store the pipeline output as drafts and close the run."""
    encounter = records.get_encounter_row(conn, encounter_id)
    patient = records.get_patient_row(conn, encounter["patient_id"])
    for step in result.get("steps") or []:
        upsert_step(conn, run_id, step)
    plan = result["plan"]
    plan_id = plans.create_plan(
        conn, actor, encounter_id, source="agents",
        interventions=[{**item, "source": item.get("source") or "agent"} for item in plan.get("interventions", [])],
        summary=str(plan.get("summary") or ""), rationale=str(plan.get("rationale") or ""),
        goals=list(plan.get("goals") or []), citations=_plan_citations(result),
        risk_narrative=result.get("risk_narrative"), critic=result.get("critic"),
        medication_review=result.get("medication_review"), agent_run_id=run_id,
        mode=result.get("mode") or "offline", model=result.get("model"),
    )
    summary_id = summaries.store_draft(conn, actor, encounter, result["discharge_summary"], agent_run_id=run_id)
    # Unsent automatic drafts of an earlier run are replaced, not piled up.
    conn.execute(
        "UPDATE reminders SET status = 'cancelled', updated_at = ? WHERE encounter_id = ? AND auto_generated = 1"
        " AND task_id IS NULL AND status = 'draft'", (util.now_iso(), encounter_id))
    reminder_ids = [
        reminders.store_draft(conn, actor, encounter, patient, draft, auto_generated=True)
        for draft in result.get("reminders") or []
    ]
    usage = result.get("usage") or {}
    critic = result.get("critic") or {}
    stored = {
        "risk_narrative": result.get("risk_narrative") or "", "plan_summary": str(plan.get("summary") or ""),
        "intervention_count": len(plan.get("interventions", [])),
        "medication_review": result.get("medication_review") or {"summary": "", "findings": [], "reconciliation_required": False},
        "followup_schedule": result.get("followup_schedule") or [], "critic": critic,
        "citations": result.get("citations") or [],
    }
    started_at = conn.execute("SELECT started_at FROM agent_runs WHERE id = ?", (run_id,)).fetchone()[0]
    completed_at = util.now_iso()
    duration_ms = result.get("duration_ms")
    if duration_ms is None:
        duration_ms = int((util.parse_iso(completed_at) - util.parse_iso(started_at)).total_seconds() * 1000)
    conn.execute(
        "UPDATE agent_runs SET status = 'completed', mode = ?, model = ?, completed_at = ?, duration_ms = ?,"
        " plan_id = ?, discharge_summary_id = ?, reminder_ids_json = ?, critic_verdict = ?, result_json = ?,"
        " llm_calls = ?, input_tokens = ?, output_tokens = ?, error = NULL WHERE id = ?",
        (result.get("mode") or "offline", result.get("model"), completed_at, int(duration_ms), plan_id, summary_id,
         util.dumps(reminder_ids), critic.get("verdict"), util.dumps(stored), int(usage.get("llm_calls") or 0),
         int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0), run_id),
    )
    engine = f"live LLM ({result.get('model')})" if result.get("mode") == "live" else "offline engine"
    audit.log(
        conn, actor, "agent_run.completed", "agent_run", run_id,
        f"AI care team run completed ({engine}): plan draft with {stored['intervention_count']} interventions, "
        f"discharge summary draft, {len(reminder_ids)} reminder drafts; critic verdict "
        f"{str(critic.get('verdict') or 'n/a').replace('_', ' ')}. All outputs await clinician review.",
        encounter_id=encounter_id, patient_id=encounter["patient_id"],
        details={"plan_id": plan_id, "discharge_summary_id": summary_id, "reminder_ids": reminder_ids,
                 "mode": result.get("mode"), "model": result.get("model"), "critic_verdict": critic.get("verdict"),
                 "usage": usage},
    )


def mark_failed(conn: sqlite3.Connection, run_id: int, error: str, actor: Mapping[str, Any] | None = None) -> None:
    row = conn.execute("SELECT r.encounter_id, e.patient_id FROM agent_runs r JOIN encounters e ON e.id = r.encounter_id"
                       " WHERE r.id = ?", (run_id,)).fetchone()
    conn.execute(
        "UPDATE agent_runs SET status = 'failed', error = ?, completed_at = ? WHERE id = ?",
        (error[:1000], util.now_iso(), run_id),
    )
    conn.execute("UPDATE agent_steps SET status = 'failed', error = COALESCE(error, 'run aborted'), completed_at = ?"
                 " WHERE run_id = ? AND status = 'running'", (util.now_iso(), run_id))
    if row is not None:
        audit.log(conn, actor, "agent_run.failed", "agent_run", run_id, f"AI care team run failed: {error[:200]}",
                  encounter_id=row["encounter_id"], patient_id=row["patient_id"], details={"error": error[:1000]})


def fail_stale_runs(conn: sqlite3.Connection) -> int:
    """At start-up: runs left 'running' by a previous process can never finish."""
    stale = [row["id"] for row in conn.execute("SELECT id FROM agent_runs WHERE status IN ('queued','running')")]
    for run_id in stale:
        mark_failed(conn, run_id, "Interrupted: the server was restarted while this run was in progress")
    return len(stale)


# ---- running ----------------------------------------------------------------------------------------------------

def _create_run(conn: sqlite3.Connection, actor: Mapping[str, Any] | None, encounter_id: int, language: str | None,
                force_offline: bool) -> tuple[int, str]:
    encounter = records.get_encounter_row(conn, encounter_id)
    records.require_active(encounter, "run the care team")
    patient = records.get_patient_row(conn, encounter["patient_id"])
    language = language or patient["preferred_language"]
    if language not in LANGUAGES:
        raise ValidationFailed({"language": f"must be one of {', '.join(LANGUAGES)}"})
    if encounter["current_assessment_id"] is None:
        raise Conflict("The encounter must be scored before the care team can run")
    running = conn.execute(
        "SELECT id FROM agent_runs WHERE encounter_id = ? AND status IN ('queued','running')", (encounter_id,)
    ).fetchone()
    if running is not None:
        raise Conflict(f"Run {running['id']} is already in progress for this encounter")
    status = ai_adapter.llm_status()
    live = status.get("mode") == "live" and not force_offline
    cursor = conn.execute(
        "INSERT INTO agent_runs (encounter_id, status, language, force_offline, mode, model, started_by, started_at)"
        " VALUES (?, 'running', ?, ?, ?, ?, ?, ?)",
        (encounter_id, language, int(force_offline), "live" if live else "offline",
         status.get("model") if live else None, actor.get("id") if actor else None, util.now_iso()),
    )
    run_id = int(cursor.lastrowid or 0)
    audit.log(conn, actor, "agent_run.started", "agent_run", run_id,
              f"AI care team run started ({'live LLM' if live else 'offline engine'}, {LANGUAGES[language]})",
              encounter_id=encounter_id, patient_id=encounter["patient_id"],
              details={"language": language, "force_offline": force_offline, "mode": "live" if live else "offline"})
    return run_id, language


def start_run(conn: sqlite3.Connection, actor: Mapping[str, Any], encounter_id: int, language: str | None,
              force_offline: bool) -> dict[str, Any]:
    """Create the run, commit, and hand it to a worker thread. Returns the AgentRun (status running)."""
    ai_adapter.service()                     # fail fast (500) if the AI layer is missing
    run_id, language = _create_run(conn, actor, encounter_id, language, force_offline)
    conn.commit()                            # the worker uses its own connection
    broker.open(run_id)
    broker.publish(run_id, "run_started", get_summary(conn, run_id))
    thread = threading.Thread(
        target=_worker, args=(run_id, encounter_id, language, force_offline, dict(actor)),
        name=f"agent-run-{run_id}", daemon=True,
    )
    thread.start()
    return get(conn, run_id)


def _worker(run_id: int, encounter_id: int, language: str, force_offline: bool, actor: dict[str, Any]) -> None:
    conn = database.connect()
    try:
        _execute(conn, run_id, encounter_id, language, force_offline, actor, STEP_DELAY_MS, publish=True)
    finally:
        conn.close()


def run_sync(conn: sqlite3.Connection, actor: Mapping[str, Any] | None, encounter_id: int, language: str | None = None,
             force_offline: bool = True) -> int:
    """Run the pipeline in the calling thread (used by seeding). Returns the run id."""
    run_id, language = _create_run(conn, actor, encounter_id, language, force_offline)
    _execute(conn, run_id, encounter_id, language, force_offline, dict(actor) if actor else None, 0, publish=False)
    return run_id


def _execute(conn: sqlite3.Connection, run_id: int, encounter_id: int, language: str, force_offline: bool,
             actor: dict[str, Any] | None, step_delay_ms: int, publish: bool) -> None:
    def on_step(event: Mapping[str, Any]) -> None:
        upsert_step(conn, run_id, event["step"])
        conn.commit()
        if publish:
            broker.publish(run_id, str(event["event"]), event["step"])

    try:
        context = build_patient_context(encounter_id, conn)
        result = ai_adapter.run_care_pipeline(context, language=language, on_step=on_step,
                                              force_offline=force_offline, step_delay_ms=step_delay_ms)
        persist_result(conn, run_id, encounter_id, result, actor)
        conn.commit()
        if publish:
            broker.publish(run_id, "run_completed", get(conn, run_id))
    except Exception as exc:  # noqa: BLE001 - a failed run must always be recorded and announced
        logger.exception("Agent run %s failed", run_id)
        conn.rollback()
        mark_failed(conn, run_id, f"{type(exc).__name__}: {exc}", actor)
        conn.commit()
        if publish:
            broker.publish(run_id, "run_failed", get(conn, run_id))


# ---- Server-Sent Events ---------------------------------------------------------------------------------------------

def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"


def _replay_from_database(run_id: int) -> Iterator[str]:
    conn = database.connect()
    try:
        run = get(conn, run_id)
        started = {key: run[key] for key in get_summary(conn, run_id)}
        yield _sse("run_started", started)
        for step in run["steps"]:
            yield _sse("step_started", {**step, "status": "running", "output_summary": "", "output": None,
                                        "citations": [], "tools_used": [], "completed_at": None,
                                        "duration_ms": None, "tokens": None, "error": None})
            if step["status"] != "running":
                yield _sse("step_failed" if step["status"] == "failed" else "step_completed", step)
        if run["status"] == "completed":
            yield _sse("run_completed", run)
        elif run["status"] == "failed":
            yield _sse("run_failed", run)
    finally:
        conn.close()


def stream(run_id: int) -> Iterator[str]:
    """SSE generator: replay everything known about the run, then follow it live until it ends."""
    if not broker.knows(run_id):
        yield from _replay_from_database(run_id)
        return
    index = 0
    last_beat = time.monotonic()
    while True:
        events = broker.wait(run_id, index, timeout=1.0)
        if events is None:                       # evicted from the broker: fall back to the database
            yield from _replay_from_database(run_id)
            return
        for event, data in events:
            index += 1
            yield _sse(event, data)
            if event in _FINAL_EVENTS:
                return
        if events:
            last_beat = time.monotonic()
        elif time.monotonic() - last_beat >= PING_SECONDS:
            last_beat = time.monotonic()
            yield ": ping\n\n"
