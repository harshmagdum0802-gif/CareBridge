"""Integration test against the REAL ML model and the REAL AI layer (offline engine).

Skipped automatically when the model has not been trained or the AI package is not importable.
Everything else in tests/ uses the stand-ins in tests/stubs.
"""
from __future__ import annotations

import importlib
import time
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.contracts import AGENT_ORDER
from app.db import database
from app.services import agent_runs, ai_adapter, ml_adapter, seeding
from tests.conftest import CLINICIAN, HIGH_RISK_FEATURES, write_sample_csv


def _real_stack_available() -> bool:
    if not settings.model_path.exists() or not settings.model_card_path.exists():
        return False
    try:
        importlib.import_module("app.ml.predictor")
        importlib.import_module("app.ai.service")
    except Exception:  # noqa: BLE001
        return False
    return True


pytestmark = pytest.mark.skipif(not _real_stack_available(), reason="trained model or app.ai.service not available")


@pytest.fixture(scope="module")
def real_client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    saved = (database._path_override, ml_adapter._predictor, ml_adapter._features, ai_adapter._service,
             agent_runs.STEP_DELAY_MS)
    folder = tmp_path_factory.mktemp("carebridge_real")
    database.configure(folder / "real.db")
    ml_adapter.use()
    ai_adapter.use()
    agent_runs.STEP_DELAY_MS = 0
    source: Path = settings.holdout_csv if settings.holdout_csv.exists() else write_sample_csv(folder / "sample.csv")
    try:
        result = seeding.seed(reset=True, source_csv=source, historical=300, inpatient=20, post_discharge=30,
                              pipeline_runs=1, log=lambda message: None)
        assert result["encounters"] == 350 and result["agent_runs"] == 1
        from app.main import app

        yield TestClient(app)
    finally:
        database._path_override, ml_adapter._predictor, ml_adapter._features, ai_adapter._service, \
            agent_runs.STEP_DELAY_MS = saved


def test_status_reports_real_model_and_knowledge_base(real_client: TestClient) -> None:
    status = real_client.get("/api/system/status").json()
    assert status["model"]["available"] and 0.5 < status["model"]["roc_auc"] < 1.0
    assert status["knowledge_base"]["documents"] >= 14 and status["knowledge_base"]["chunks"] > 20
    assert status["llm"]["mode"] in ("live", "offline")
    card = real_client.get("/api/model/card").json()
    assert card["thresholds"] == status["model"]["thresholds"] and len(card["tiers"]) == 4
    reference = real_client.get("/api/system/reference").json()
    assert len(reference["feature_schema"]) == 24 and len(reference["tiers"]) == 4


def test_ingest_review_and_generate_with_real_engines(real_client: TestClient) -> None:
    created = real_client.post("/api/patients", headers=CLINICIAN, json={
        "first_name": "Asha", "last_name": "Kulkarni", "age": 74, "gender": "Female", "preferred_language": "hi",
        "lives_alone": True, "features": HIGH_RISK_FEATURES})
    assert created.status_code == 201, created.text
    detail = created.json()
    encounter_id = detail["encounter"]["id"]
    assert detail["risk"]["tier"] in ("high", "critical") and len(detail["risk"]["drivers"]) >= 3
    plan = detail["plan"]
    assert plan["status"] == "pending_review" and len(plan["interventions"]) >= 3 and plan["summary"]
    known_docs = {doc["doc_id"] for doc in real_client.get("/api/kb/documents").json()}
    assert plan["citations"] and {c["doc_id"] for c in plan["citations"]} <= known_docs
    ids = [c["id"] for c in plan["citations"]]
    assert len(ids) == len(set(ids))
    for intervention in plan["interventions"]:
        assert {c["id"] for c in intervention["citations"]} <= set(ids)

    approved = real_client.post("/api/reviews", headers=CLINICIAN, json={
        "target_type": "plan", "target_id": plan["id"], "decision": "approve"})
    assert approved.status_code == 201 and approved.json()["created_task_ids"]

    summary = real_client.post(f"/api/encounters/{encounter_id}/discharge-summary", json={"language": "hi"}).json()
    assert summary["status"] == "draft" and summary["language"] == "hi"
    assert [s["key"] for s in summary["content"]["sections"]] == [
        "why_in_hospital", "what_we_did", "medications", "self_care", "warning_signs", "appointments", "contacts"]
    assert {m["name"] for m in summary["content"]["medications"]} == {"insulin", "metformin"}
    edited = real_client.patch(f"/api/discharge-summaries/{summary['id']}", json={"greeting": "नमस्ते आशा जी,"}).json()
    assert "नमस्ते आशा जी," in edited["content"]["plain_text"]

    reminder = real_client.post("/api/reminders/generate", json={
        "encounter_id": encounter_id, "channel": "sms", "purpose": "followup_call_notice",
        "task_id": approved.json()["created_task_ids"][0]}).json()
    assert reminder["language"] == "hi" and reminder["status"] == "draft" and 0 < len(reminder["body"]) <= 320
    assert settings.callback_phone in reminder["body"]

    what_if = real_client.post("/api/risk/what-if", json={
        "encounter_id": encounter_id, "overrides": {"number_inpatient": 0, "number_emergency": 0}}).json()
    assert what_if["delta_probability"] < 0


def test_agent_pipeline_with_real_offline_engine(real_client: TestClient) -> None:
    created = real_client.post("/api/patients", headers=CLINICIAN, json={
        "age": 81, "gender": "Male", "preferred_language": "en", "features": HIGH_RISK_FEATURES}).json()
    started = real_client.post("/api/agents/runs", headers=CLINICIAN, json={
        "encounter_id": created["encounter"]["id"], "force_offline": True})
    assert started.status_code == 202, started.text
    deadline = time.monotonic() + 120
    run: dict[str, Any] = {}
    while time.monotonic() < deadline:
        run = real_client.get(f"/api/agents/runs/{started.json()['id']}").json()
        if run["status"] in ("completed", "failed"):
            break
        time.sleep(0.2)
    assert run["status"] == "completed", run.get("error")
    assert run["mode"] == "offline" and run["model"] is None
    assert [step["agent"] for step in run["steps"]][:8] == list(AGENT_ORDER)
    assert [step["index"] for step in run["steps"]] == list(range(len(run["steps"])))
    plan = real_client.get(f"/api/plans/{run['result']['plan_id']}").json()
    assert plan["source"] == "agents" and plan["status"] == "pending_review" and plan["critic"]["checks_run"]
    assert plan["medication_review"] is not None and plan["risk_narrative"]
    summary = real_client.get(f"/api/discharge-summaries/{run['result']['discharge_summary_id']}").json()
    assert summary["status"] == "draft" and len(summary["content"]["sections"]) == 7
    stream = real_client.get(f"/api/agents/runs/{run['id']}/stream").text
    assert stream.startswith("event: run_started") and "event: run_completed" in stream


def test_rag_search_and_chat_with_real_engine(real_client: TestClient) -> None:
    search = real_client.get("/api/kb/search", params={"q": "home visit after discharge for frequent admissions"}).json()
    assert search["results"] and 0 <= search["results"][0]["score"] <= 1
    answer = real_client.post("/api/chat", json={"message": "What should a 48-hour follow-up call cover?"}).json()
    assert answer["message"]["grounded"] is True and answer["message"]["citations"]
    assert answer["message"]["mode"] in ("live", "offline")
    assert real_client.get("/api/dashboard/kpis").json()["historical_discharges"] == 300
