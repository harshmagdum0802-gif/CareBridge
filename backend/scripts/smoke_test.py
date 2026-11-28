"""End-to-end smoke test: exercises every endpoint in docs/API_CONTRACT.md section 16
against a running backend, asserting on the response shapes the contract specifies.

Usage (from backend/, with the server already running on port 8000):
    .venv\\Scripts\\python.exe scripts\\smoke_test.py [--base http://localhost:8000] [--only worklist]

Exit code 0 when every check passes, 1 otherwise. Nothing is mocked: the script talks HTTP to
the real FastAPI app, the real trained model and the real AI layer (offline engine without a key).
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
from typing import Any, Iterable

import httpx

BASE = "http://localhost:8000"
COORDINATOR = 0  # filled from /api/users
CLINICIAN = 0
ADMIN = 0

PASSED: list[str] = []
FAILED: list[str] = []
STATE: dict[str, Any] = {}
_client: httpx.Client | None = None


# ---- tiny test harness -------------------------------------------------------------------

class CheckError(AssertionError):
    pass


def need(cond: Any, message: str) -> None:
    if not cond:
        raise CheckError(message)


def keys(obj: Any, *names: str, where: str = "object") -> None:
    need(isinstance(obj, dict), f"{where}: expected an object, got {type(obj).__name__}")
    missing = [n for n in names if n not in obj]
    need(not missing, f"{where}: missing keys {missing} (got {sorted(obj)[:16]})")


def paginated(obj: Any, where: str) -> list[dict]:
    keys(obj, "items", "page", "page_size", "total", where=where)
    need(isinstance(obj["items"], list), f"{where}: items is not a list")
    return obj["items"]


def step(name: str):
    def wrap(fn):
        fn._smoke_name = name  # type: ignore[attr-defined]
        return fn
    return wrap


def client() -> httpx.Client:
    assert _client is not None
    return _client


def req(method: str, path: str, *, user: int | None = None, expect: int | Iterable[int] = 200,
        **kw) -> httpx.Response:
    headers = dict(kw.pop("headers", {}))
    if user:
        headers["X-User-Id"] = str(user)
    resp = client().request(method, path, headers=headers, **kw)
    allowed = {expect} if isinstance(expect, int) else set(expect)
    if resp.status_code not in allowed:
        raise CheckError(f"{method} {path} -> {resp.status_code} (expected {sorted(allowed)}): "
                         f"{resp.text[:400]}")
    return resp


def get(path: str, **kw) -> Any:
    return req("GET", path, **kw).json()


def post(path: str, **kw) -> Any:
    resp = req("POST", path, expect=kw.pop("expect", (200, 201)), **kw)
    return resp.json() if resp.content else None


def patch(path: str, **kw) -> Any:
    return req("PATCH", path, **kw).json()


def error_envelope(resp: httpx.Response, where: str) -> None:
    body = resp.json()
    keys(body, "error", where=where)
    keys(body["error"], "code", "message", where=f"{where}.error")


def has_script(text: str, lo: str, hi: str) -> bool:
    return any(lo <= ch <= hi for ch in text)


# ---- 1. system ---------------------------------------------------------------------------

@step("system: health, status, reference, users")
def t_system() -> None:
    global COORDINATOR, CLINICIAN, ADMIN
    health = get("/api/health")
    keys(health, "status", "version", where="health")
    need(health["status"] == "ok", f"health status is {health['status']!r}")

    status = get("/api/system/status")
    keys(status, "app_version", "llm", "model", "knowledge_base", "database", where="system/status")
    keys(status["llm"], "mode", "reason", where="status.llm")
    need(status["llm"]["mode"] in ("live", "offline"), f"unknown llm mode {status['llm']['mode']!r}")
    STATE["llm_mode"] = status["llm"]["mode"]
    keys(status["model"], "available", "model_version", "algorithm", "thresholds", where="status.model")
    need(status["model"]["available"], "the risk model is not loaded on the server")
    need(status["knowledge_base"]["documents"] >= 10,
         f"knowledge base has only {status['knowledge_base']['documents']} documents")

    ref = get("/api/system/reference")
    for field in ("users", "feature_schema", "intervention_catalog", "task_outcomes",
                  "reminder_purposes", "languages", "departments", "tiers"):
        need(ref.get(field), f"system/reference.{field} is empty (the frontend depends on it)")
    need(len(ref["feature_schema"]) >= 20, "feature_schema has fewer than 20 specs")
    STATE["schema"] = ref["feature_schema"]
    STATE["department"] = ref["departments"][0]["name"]
    languages = [lang["value"] for lang in ref["languages"]]
    for language in ("en", "hi", "mr", "ta", "te", "bn", "es"):
        need(language in languages, f"language {language} missing from /api/system/reference")

    rows = get("/api/users")
    rows = rows["items"] if isinstance(rows, dict) else rows
    need(rows, "/api/users returned nothing")
    by_role: dict[str, int] = {}
    for user in rows:
        keys(user, "id", "name", "role", where="user")
        by_role.setdefault(user["role"], user["id"])
    need("coordinator" in by_role and "clinician" in by_role,
         f"need a coordinator and a clinician in /api/users, got {sorted(by_role)}")
    COORDINATOR, CLINICIAN = by_role["coordinator"], by_role["clinician"]
    ADMIN = by_role.get("admin") or by_role.get("administrator") or CLINICIAN

    me = get("/api/users/me", user=CLINICIAN)
    keys(me, "id", "name", "role", where="users/me")
    need(me["id"] == CLINICIAN, "users/me ignored the X-User-Id header")

    error_envelope(req("GET", "/api/patients/999999999", user=COORDINATOR, expect=404), "404 body")


# ---- 2. patients, encounters, ingestion --------------------------------------------------

@step("patients: list, detail, encounter, risk, timeline, patch, rescore")
def t_patients() -> None:
    items = paginated(get("/api/patients?page_size=5", user=COORDINATOR), "patients")
    need(items, "no patients in the database: run scripts/seed.py --reset")
    for patient in items:
        keys(patient, "patient_id", "encounter_id", "mrn", "name", "age", "risk", where="patient row")
    need(paginated(get("/api/patients?cohort=active&page_size=25", user=COORDINATOR),
                   "patients?cohort=active"), "no active patients")

    detail = get(f"/api/patients/{items[0]['patient_id']}", user=COORDINATOR)
    keys(detail, "patient", "encounters", "current_encounter_id", where="patient detail")

    rows = paginated(get("/api/worklist?page_size=50", user=COORDINATOR), "worklist")
    need(rows, "worklist is empty")
    for row in rows[:5]:
        keys(row, "encounter_id", "patient_id", "name", "risk", "priority_score",
             "priority_reasons", "suggested_interventions", "top_drivers", where="worklist row")
        keys(row["risk"], "probability", "tier", where="worklist row risk")
    chosen = next((r for r in rows if r["risk"]["tier"] in ("high", "critical") and r["plan_id"]), rows[0])
    STATE["encounter_id"] = chosen["encounter_id"]
    STATE["plan_id"] = chosen["plan_id"]

    enc = get(f"/api/encounters/{STATE['encounter_id']}", user=COORDINATOR)
    keys(enc, "encounter", "patient", "risk", "features", "diagnoses", "medications",
         "plan", "tasks", "reminders", where="encounter detail")
    keys(enc["risk"], "probability", "tier", "drivers", "percentile", where="encounter.risk")
    need(enc["risk"]["drivers"], "the risk assessment has no drivers")
    for driver in enc["risk"]["drivers"]:
        keys(driver, "feature", "label", "contribution", "explanation", where="driver")
    STATE["patient_id"] = enc["patient"]["id"]
    STATE["features"] = enc["features"]

    timeline = get(f"/api/encounters/{STATE['encounter_id']}/timeline", user=COORDINATOR)
    need(isinstance(timeline, list), "timeline is not a list")
    if timeline:
        keys(timeline[0], "id", "at", "action", "title", where="timeline event")

    keys(patch(f"/api/encounters/{STATE['encounter_id']}", user=COORDINATOR,
               json={"coordinator_id": COORDINATOR}), "encounter", where="encounter patch")

    keys(get(f"/api/encounters/{STATE['encounter_id']}/risk", user=COORDINATOR),
         "probability", "tier", "drivers", where="encounter risk")
    history = get(f"/api/encounters/{STATE['encounter_id']}/risk/history", user=COORDINATOR)
    need(isinstance(history, list) and history, "risk history is empty")

    keys(post(f"/api/encounters/{STATE['encounter_id']}/rescore", user=COORDINATOR, json={}),
         "probability", "tier", where="rescore")


@step("ingestion: manual create, CSV template, CSV upload, 422 validation")
def t_ingestion() -> None:
    features: dict[str, Any] = {}
    for spec in STATE["schema"]:
        if spec.get("default") is not None:
            features[spec["key"]] = spec["default"]
        elif spec.get("choices"):
            features[spec["key"]] = spec["choices"][0]["value"]
        else:
            features[spec["key"]] = spec.get("min", 1)
    # ICD-9 fields have no default: the intake form asks for them explicitly.
    features.update({"diag_1": "428", "diag_2": "250.02", "diag_3": "496"})
    created = post("/api/patients", user=COORDINATOR, json={
        "first_name": "Smoke", "last_name": "Test", "age": 68, "gender": "Female",
        "preferred_language": "en", "department": STATE["department"],
        "status": "inpatient", "features": features})
    keys(created, "patient", "encounter", "risk", where="create patient")
    keys(created["risk"], "probability", "tier", "drivers", where="new patient risk")
    STATE["created_encounter_id"] = created["encounter"]["id"]

    bad = req("POST", "/api/patients", user=COORDINATOR, expect=422,
              json={"age": 70, "gender": "Female",
                    "features": dict(features, race="NotARace", gender="NotAGender")})
    envelope = bad.json()
    keys(envelope, "error", where="422 body")
    need(envelope["error"].get("fields") or envelope["error"].get("details"),
         f"422 envelope carries no field information: {json.dumps(envelope)[:250]}")

    template = req("GET", "/api/patients/upload/template", user=COORDINATOR)
    lines = [line for line in template.text.splitlines() if line.strip()]
    need(len(lines) >= 2 and "," in lines[0], "the CSV template has no header and example row")
    csv_text = "\n".join(lines[:3])
    report = post("/api/patients/upload", user=COORDINATOR,
                  files={"file": ("smoke.csv", io.BytesIO(csv_text.encode()), "text/csv")})
    keys(report, "filename", "rows_received", "created", "failed", "errors",
         "encounter_ids", "tier_counts", "preview", where="CsvUploadResult")
    need(report["created"] >= 1, f"CSV upload created nothing: {json.dumps(report)[:300]}")
    need(len(report["encounter_ids"]) == report["created"], "encounter_ids does not match created")


@step("risk: score, what-if, model card")
def t_risk() -> None:
    keys(post("/api/risk/score", user=COORDINATOR, json={"features": STATE["features"]}),
         "probability", "tier", "drivers", where="risk/score")

    whatif = post("/api/risk/what-if", user=COORDINATOR, json={
        "encounter_id": STATE["encounter_id"],
        "overrides": {"number_inpatient": 0, "number_emergency": 0}})
    keys(whatif, "baseline", "scenario", "changes", "delta_probability", "tier_changed",
         where="what-if")
    keys(whatif["baseline"], "probability", "tier", where="what-if.baseline")
    keys(whatif["scenario"], "probability", "tier", where="what-if.scenario")
    need(whatif["scenario"]["probability"] <= whatif["baseline"]["probability"] + 1e-9,
         "removing prior admissions did not lower the risk")

    card = get("/api/model/card", user=COORDINATOR)
    keys(card, "model_version", "algorithm", "metrics", "thresholds", "global_importance",
         "fairness", "limitations", where="model card")
    need(0.5 < float(card["metrics"]["roc_auc"]) < 1.0,
         f"implausible ROC AUC: {card['metrics']['roc_auc']}")


# ---- 3. worklist, plans, interventions, review -------------------------------------------

@step("worklist: assign, export CSV")
def t_worklist() -> None:
    post("/api/worklist/assign", user=COORDINATOR,
         json={"encounter_ids": [STATE["encounter_id"]], "coordinator_id": COORDINATOR})
    export = req("GET", "/api/worklist/export", user=COORDINATOR)
    need("text/csv" in export.headers.get("content-type", ""),
         f"worklist export is not CSV: {export.headers.get('content-type')}")
    need(len(export.text.splitlines()) > 1, "worklist export has no rows")


@step("plans: catalog, plan detail with citations, interventions, patch, status rule")
def t_plans() -> None:
    catalog = get("/api/interventions/catalog", user=COORDINATOR)
    catalog = catalog["items"] if isinstance(catalog, dict) else catalog
    need(catalog, "intervention catalog is empty")
    keys(catalog[0], "type", "label", where="catalog entry")

    plans = get(f"/api/encounters/{STATE['encounter_id']}/plans", user=COORDINATOR)
    plans = plans["items"] if isinstance(plans, dict) else plans
    if not plans:
        regen = post(f"/api/encounters/{STATE['encounter_id']}/plans/regenerate",
                     user=COORDINATOR, json={})
        plans = [regen.get("plan", regen)]
    plan_id = STATE.get("plan_id") or plans[0]["id"]
    plan = get(f"/api/plans/{plan_id}", user=COORDINATOR)
    keys(plan, "id", "status", "version", "interventions", "citations", "risk_narrative",
         "mode", "source", where="plan detail")
    need(plan["interventions"], "the plan has no interventions")
    for item in plan["interventions"]:
        keys(item, "id", "type", "title", "status", "priority", "owner_role", where="intervention")
    need(plan["citations"], "the plan carries no citations")
    keys(plan["citations"][0], "id", "doc_id", "doc_title", "snippet", where="plan citation")
    STATE["plan_id"] = plan_id
    chosen = next((i for i in plan["interventions"] if i["status"] == "proposed"),
                  plan["interventions"][0])
    STATE["intervention_id"] = chosen["id"]

    paginated(get(f"/api/interventions?encounter_id={STATE['encounter_id']}", user=COORDINATOR),
              "interventions")
    keys(patch(f"/api/interventions/{STATE['intervention_id']}", user=COORDINATOR,
               json={"description": "Smoke-test note."}), "id", where="intervention patch")
    if chosen["status"] == "proposed":
        refused = req("PATCH", f"/api/interventions/{STATE['intervention_id']}", user=COORDINATOR,
                      json={"status": "approved"}, expect=(409, 403))
        error_envelope(refused, "proposed->approved refusal")


@step("review: clinician sign-off rule, risk flag, plan, audit trail")
def t_review() -> None:
    items = paginated(get("/api/reviews/queue?page_size=50", user=CLINICIAN), "reviews/queue")
    need(items, "the review queue is empty: nothing to review in the demo")
    for item in items[:5]:
        keys(item, "encounter_id", "patient", "encounter", "risk", "plan", "pending",
             "waiting_since", "waiting_hours", "priority_score", "can_review", where="queue item")
    keys(get("/api/reviews/stats", user=CLINICIAN),
         "pending_total", "pending_risk_flags", "pending_plans", "pending_summaries",
         "reviewed_today", where="reviews/stats")

    high = next((item for item in items
                 if item["risk"]["tier"] in ("high", "critical")
                 and any(p["target_type"] == "risk_flag" for p in item["pending"])), None)
    need(high, "no high/critical risk flag pending review to test the sign-off rule")
    flag = next(p for p in high["pending"] if p["target_type"] == "risk_flag")

    # Server-side rule: a coordinator may not sign off a high/critical risk flag.
    denied = req("POST", "/api/reviews", user=COORDINATOR, expect=403, json={
        "target_type": "risk_flag", "target_id": flag["target_id"], "decision": "approve"})
    error_envelope(denied, "coordinator sign-off refusal")

    confirmed = post("/api/reviews", user=CLINICIAN, json={
        "target_type": "risk_flag", "target_id": flag["target_id"], "decision": "approve",
        "notes": "Smoke test: confirmed."})
    keys(confirmed, "review", "encounter_id", "target_status", where="review decision")
    keys(confirmed["review"], "id", "decision", "reviewer", "tier_at_review", where="review")
    need(confirmed["target_status"] == "confirmed",
         f"risk flag status after approval is {confirmed['target_status']!r}")
    STATE["reviewed_encounter"] = confirmed["encounter_id"]

    plan_pending = next((p for p in high["pending"] if p["target_type"] == "plan"), None)
    if plan_pending:
        plan = get(f"/api/plans/{plan_pending['target_id']}", user=CLINICIAN)
        kept = [{"id": i["id"], "type": i["type"], "title": i["title"],
                 "priority": i["priority"], "owner_role": i["owner_role"],
                 "due_in_days": i.get("due_in_days") or 3}
                for i in plan["interventions"][:2]]
        decided = post("/api/reviews", user=CLINICIAN, json={
            "target_type": "plan", "target_id": plan_pending["target_id"], "decision": "modify",
            "notes": "Smoke test: trimmed to the two highest-value actions.",
            "modifications": {"interventions": kept}})
        keys(decided, "review", "target_status", where="plan review decision")
        after = get(f"/api/plans/{plan_pending['target_id']}", user=CLINICIAN)
        need(after["status"] in ("active", "modified"),
             f"plan status after a modify decision is {after['status']!r}")

    need(paginated(get(f"/api/reviews?encounter_id={STATE['reviewed_encounter']}", user=CLINICIAN),
                   "reviews history"), "the review was not recorded in the history")

    rows = paginated(get(f"/api/audit?encounter_id={STATE['reviewed_encounter']}&page_size=20",
                         user=ADMIN), "audit")
    need(rows, "no audit rows after a review decision")
    keys(rows[0], "id", "at", "action", "actor_name", "actor_role", "summary", where="audit row")
    need(get("/api/audit/actions", user=ADMIN), "/api/audit/actions is empty")


# ---- 4. follow-ups and reminders ---------------------------------------------------------

@step("follow-ups: summary, list, create, detail, outcome")
def t_followups() -> None:
    keys(get("/api/followups/summary", user=COORDINATOR),
         "open", "overdue", "due_today", "by_status", "by_outcome", where="followups/summary")
    paginated(get("/api/followups?page_size=20", user=COORDINATOR), "followups")

    due = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 3 * 86400))
    created = post("/api/followups", user=COORDINATOR, json={
        "encounter_id": STATE["encounter_id"], "title": "Smoke-test follow-up call",
        "channel": "phone", "owner_role": "coordinator", "assigned_to": COORDINATOR,
        "due_at": due})
    keys(created, "id", "status", "due_at", where="created task")
    task_id = created["id"]
    need(get(f"/api/followups/{task_id}", user=COORDINATOR)["id"] == task_id,
         "follow-up detail returned the wrong task")
    done = patch(f"/api/followups/{task_id}", user=COORDINATOR, json={
        "status": "completed", "outcome": "reached_stable",
        "outcome_notes": "Smoke test: patient stable."})
    need(done["status"] == "completed" and done["outcome"] == "reached_stable",
         f"outcome not recorded: {json.dumps(done)[:200]}")


@step("reminders: generate (Hindi), edit, simulated send, run-due, stats")
def t_reminders() -> None:
    keys(get("/api/reminders/stats", user=COORDINATOR),
         "drafts", "sent_total", "by_channel", "by_language", where="reminders/stats")
    paginated(get("/api/reminders?page_size=20", user=COORDINATOR), "reminders")

    draft = post("/api/reminders/generate", user=COORDINATOR, json={
        "encounter_id": STATE["encounter_id"], "channel": "sms",
        "purpose": "followup_call_notice", "language": "hi"})
    keys(draft, "id", "channel", "body", "status", "language", where="reminder draft")
    need(draft["status"] == "draft", f"a generated reminder must be a draft, got {draft['status']!r}")
    need(draft["body"].strip(), "the reminder body is empty")
    need(has_script(draft["body"], "ऀ", "ॿ"),
         "the Hindi reminder contains no Devanagari text")

    reminder_id = draft["id"]
    need(get(f"/api/reminders/{reminder_id}", user=COORDINATOR)["id"] == reminder_id,
         "reminder detail returned the wrong row")
    patched = patch(f"/api/reminders/{reminder_id}", user=COORDINATOR,
                    json={"body": draft["body"] + " (reviewed)"})
    need("(reviewed)" in patched["body"], "the reminder edit was not saved")

    sent = post(f"/api/reminders/{reminder_id}/send", user=COORDINATOR, json={})
    keys(sent, "status", where="reminder send")
    need(sent["status"] in ("sent", "scheduled", "queued"),
         f"after a simulated send the status is {sent['status']!r}")
    need(isinstance(post("/api/reminders/run-due", user=COORDINATOR,
                         json={"within_hours": 72}), dict), "run-due has an unexpected shape")


# ---- 5. discharge summaries --------------------------------------------------------------

@step("discharge summary: en/hi/ta, edit, clinician approval gate, plain text")
def t_discharge() -> None:
    summary_ids: dict[str, int] = {}
    for language in ("en", "hi", "ta"):
        draft = post(f"/api/encounters/{STATE['encounter_id']}/discharge-summary",
                     user=COORDINATOR, json={"language": language, "reading_level": "simple"})
        keys(draft, "id", "language", "status", "content", "version", where=f"summary ({language})")
        need(draft["language"] == language, f"asked for {language}, got {draft['language']}")
        need(draft["status"] == "draft",
             f"a generated summary must be a draft, got {draft['status']!r}")
        content = draft["content"]
        keys(content, "title", "sections", "medications", where=f"summary content ({language})")
        need(len(content["sections"]) >= 5,
             f"{language} summary has only {len(content['sections'])} sections")
        need(all(section.get("body", "").strip() or section.get("items")
                 for section in content["sections"]),
             f"{language} summary has an empty section")
        summary_ids[language] = draft["id"]
    need(len(set(summary_ids.values())) == 3, "the three languages reused the same summary row")

    hindi = get(f"/api/discharge-summaries/{summary_ids['hi']}", user=COORDINATOR)
    need(has_script(json.dumps(hindi["content"]["sections"], ensure_ascii=False),
                    "ऀ", "ॿ"), "the Hindi summary contains no Devanagari text")
    tamil = get(f"/api/discharge-summaries/{summary_ids['ta']}", user=COORDINATOR)
    need(has_script(json.dumps(tamil["content"]["sections"], ensure_ascii=False),
                    "஀", "௿"), "the Tamil summary contains no Tamil script")

    listed = get(f"/api/encounters/{STATE['encounter_id']}/discharge-summary", user=COORDINATOR)
    need(isinstance(listed, list) and listed, "the encounter has no discharge summaries")

    summary_id = summary_ids["en"]
    edited = patch(f"/api/discharge-summaries/{summary_id}", user=COORDINATOR,
                   json={"greeting": "Hello from the smoke test,"})
    need(edited["content"]["greeting"].startswith("Hello from the smoke test"),
         "the summary edit was not saved")
    need(edited["edited"] is True, "the edited flag was not set")

    approved = post("/api/reviews", user=CLINICIAN, json={
        "target_type": "discharge_summary", "target_id": summary_id, "decision": "approve",
        "notes": "Smoke test: approved."})
    keys(approved, "review", "target_status", where="summary approval")
    need(approved["target_status"] == "approved",
         f"summary status after approval is {approved['target_status']!r}")

    text = req("GET", f"/api/discharge-summaries/{summary_id}/text", user=COORDINATOR)
    need(len(text.text) > 200, "the plain-text summary is suspiciously short")


# ---- 6. agents, RAG, chat ----------------------------------------------------------------

@step("agents: roster, live SSE run, trace with citations, run history")
def t_agents() -> None:
    roster = get("/api/agents", user=COORDINATOR)
    roster = roster["items"] if isinstance(roster, dict) else roster
    need(len(roster) >= 6, f"only {len(roster)} agents in the roster")
    for agent in roster:
        keys(agent, "key", "name", "role", "description", "tools", "order", where="agent")

    target = STATE.get("created_encounter_id") or STATE["encounter_id"]
    started = post("/api/agents/runs", user=COORDINATOR, expect=(200, 201, 202),
                   json={"encounter_id": target, "language": "en"})
    keys(started, "id", "status", where="agent run")
    run_id = started["id"]

    events: list[tuple[str, dict]] = []
    with client().stream("GET", f"/api/agents/runs/{run_id}/stream", timeout=240.0) as resp:
        need(resp.status_code == 200, f"SSE stream returned {resp.status_code}")
        need("text/event-stream" in resp.headers.get("content-type", ""),
             f"stream content-type is {resp.headers.get('content-type')}")
        name = None
        for line in resp.iter_lines():
            line = line.rstrip("\r")
            if line.startswith("event:"):
                name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                payload = line.split(":", 1)[1].strip()
                try:
                    data = json.loads(payload)
                except json.JSONDecodeError:
                    data = {"raw": payload}
                events.append((name or "message", data))
                if name in ("run_completed", "run_failed"):
                    break
    names = [n for n, _ in events]
    need("run_started" in names, f"no run_started event (saw {names[:6]})")
    need(names.count("step_completed") >= 7,
         f"only {names.count('step_completed')} step_completed events: {names}")
    need("step_failed" not in names,
         f"a step failed: {[d for n, d in events if n == 'step_failed'][:1]}")
    need(names[-1] == "run_completed", f"the stream ended with {names[-1]!r}")

    run = get(f"/api/agents/runs/{run_id}", user=COORDINATOR)
    keys(run, "id", "status", "steps", "mode", where="agent run detail")
    need(run["status"] == "completed", f"run status is {run['status']!r}")
    for stp in run["steps"]:
        keys(stp, "agent", "status", "duration_ms", where="agent step")
    need(any(stp.get("citations") for stp in run["steps"]), "no agent step produced citations")
    need(run["mode"] in ("live", "offline"), f"run mode is {run['mode']!r}")
    paginated(get("/api/agents/runs?page_size=10", user=COORDINATOR), "agent runs")


@step("knowledge base and chat: documents, hybrid search, grounded answer with citations")
def t_rag_chat() -> None:
    docs = get("/api/kb/documents", user=COORDINATOR)
    docs = docs["items"] if isinstance(docs, dict) else docs
    need(len(docs) >= 10, f"only {len(docs)} knowledge-base documents")
    keys(docs[0], "doc_id", "title", "category", "chunk_count", where="kb document")
    doc = get(f"/api/kb/documents/{docs[0]['doc_id']}", user=COORDINATOR)
    keys(doc, "doc_id", "title", "content", "chunks", where="kb document detail")
    need(doc["content"].strip(), "the knowledge-base document has no text")

    search = get("/api/kb/search?q=heart%20failure%20discharge%20follow-up", user=COORDINATOR)
    keys(search, "query", "method", "results", where="kb search")
    need(search["results"], "hybrid search returned nothing for a heart-failure query")
    keys(search["results"][0], "chunk_id", "doc_id", "score", where="search hit")

    need(get("/api/chat/suggestions", user=COORDINATOR), "/api/chat/suggestions is empty")

    answer = post("/api/chat", user=COORDINATOR, json={
        "message": "What should the 48-hour follow-up call for a high-risk heart failure patient cover?",
        "encounter_id": STATE["encounter_id"]})
    keys(answer, "session_id", "user_message", "message", "used_patient_context",
         "suggested_questions", where="chat response")
    message = answer["message"]
    keys(message, "id", "role", "content", "citations", "mode", "grounded", where="chat message")
    need(message["content"].strip(), "the chat answer is empty")
    need(message["citations"], "the chat answer has no citations")
    for citation in message["citations"]:
        keys(citation, "id", "doc_id", "doc_title", "snippet", where="citation")
    need(any(f"[{c['id']}]" in message["content"] for c in message["citations"]),
         "no citation marker appears in the chat answer text")

    session = get(f"/api/chat/sessions/{answer['session_id']}", user=COORDINATOR)
    keys(session, "id", "messages", where="chat session")
    need(len(session["messages"]) >= 2, "the chat session did not record the exchange")


# ---- 7. dashboard and capacity -----------------------------------------------------------

@step("dashboard: kpis, trends, departments, distribution, drivers, effectiveness, workload")
def t_dashboard() -> None:
    kpis = get("/api/dashboard/kpis", user=ADMIN)
    keys(kpis, "readmission_rate", "active_patients", "high_risk_active", where="dashboard/kpis")
    keys(kpis["readmission_rate"], "value", "delta_vs_prior", where="kpi readmission_rate")

    trends = get("/api/dashboard/readmission-trends", user=ADMIN)
    keys(trends, "periods", "overall", where="readmission trends")
    need(trends["periods"], "readmission trends have no periods")

    departments = get("/api/dashboard/departments", user=ADMIN)
    departments = departments["items"] if isinstance(departments, dict) else departments
    need(departments, "department breakdown is empty")
    keys(departments[0], "department", "discharges", "readmission_rate", where="department row")

    distribution = get("/api/dashboard/risk-distribution", user=ADMIN)
    keys(distribution, "by_tier", where="risk distribution")
    need(distribution["by_tier"], "risk distribution has no tiers")

    drivers = get("/api/dashboard/top-drivers", user=ADMIN)
    drivers = drivers["items"] if isinstance(drivers, dict) else drivers
    need(drivers, "top drivers are empty")
    keys(drivers[0], "feature", "label", "share_pct", where="top driver")

    need(get("/api/dashboard/intervention-effectiveness", user=ADMIN), "effectiveness is empty")
    need(get("/api/dashboard/coordinator-workload", user=ADMIN), "coordinator workload is empty")


@step("capacity: estimate and what-if simulation")
def t_capacity() -> None:
    estimate = get("/api/capacity/estimate", user=ADMIN)
    keys(estimate, "params", "scenario", "current_plans", "by_department", "by_tier",
         "sensitivity", "assumptions", where="capacity estimate")
    keys(estimate["scenario"], "readmissions_avoided", "bed_days_avoided", "cost_avoided",
         "net_savings", where="capacity scenario")
    need(estimate["assumptions"], "the capacity estimate lists no assumptions")

    baseline = post("/api/capacity/simulate", user=ADMIN, json={
        "coverage": 0.4, "relative_risk_reduction": 0.15,
        "target_tiers": ["high", "critical"], "horizon_days": 90})
    better = post("/api/capacity/simulate", user=ADMIN, json={
        "coverage": 0.9, "relative_risk_reduction": 0.3,
        "target_tiers": ["moderate", "high", "critical"], "horizon_days": 90})
    keys(better, "scenario", "sensitivity", where="capacity simulation")
    need(better["scenario"]["bed_days_avoided"] > baseline["scenario"]["bed_days_avoided"],
         f"wider coverage did not avoid more bed-days "
         f"({better['scenario']['bed_days_avoided']} vs {baseline['scenario']['bed_days_avoided']})")
    need(len(better["sensitivity"]) >= 5, "the sensitivity curve is too short")


# ---- 8. the SPA ---------------------------------------------------------------------------

@step("frontend: SPA served with fallback and a loadable JS bundle")
def t_spa() -> None:
    html = req("GET", "/").text
    need('id="root"' in html or "id='root'" in html,
         "the server did not return the built SPA at /")
    deep = req("GET", "/worklist")
    need(deep.text[:200] == html[:200], "SPA fallback did not serve index.html for /worklist")
    error_envelope(req("GET", "/api/definitely-not-a-route", expect=404), "unknown /api route")

    scripts = re.findall(r'<script[^>]+src="([^"]+)"', html)
    need(scripts, "index.html references no script bundle")
    for src in scripts:
        asset = req("GET", src)
        need(len(asset.content) > 10_000, f"{src} is only {len(asset.content)} bytes")


STEPS = [t_system, t_patients, t_ingestion, t_risk, t_worklist, t_plans, t_review,
         t_followups, t_reminders, t_discharge, t_agents, t_rag_chat, t_dashboard,
         t_capacity, t_spa]


def main() -> int:
    global _client
    parser = argparse.ArgumentParser(description="CareBridge AI end-to-end smoke test")
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--only", default=None, help="substring of a step name to run alone")
    args = parser.parse_args()

    _client = httpx.Client(base_url=args.base.rstrip("/"), timeout=120.0)
    print(f"Smoke test against {args.base}\n" + "-" * 72)
    started = time.time()
    for fn in STEPS:
        name = fn._smoke_name  # type: ignore[attr-defined]
        if args.only and args.only.lower() not in name.lower():
            continue
        t0 = time.time()
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            FAILED.append(f"{name}: {exc}")
            print(f"FAIL  {name}  ({time.time() - t0:.1f}s)\n      {exc}")
        else:
            PASSED.append(name)
            print(f"ok    {name}  ({time.time() - t0:.1f}s)")
    print("-" * 72)
    print(f"{len(PASSED)} passed, {len(FAILED)} failed in {time.time() - started:.1f}s "
          f"(LLM mode: {STATE.get('llm_mode', '?')})")
    for failure in FAILED:
        print(f"  FAILED: {failure}")
    _client.close()
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
