"""Agent pipeline (persisted trace + SSE), knowledge base, chat, dashboard, capacity, audit."""
from __future__ import annotations

import json
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import CLINICIAN, COORDINATOR, create_patient


def wait_for_run(client: TestClient, run_id: int, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agents/runs/{run_id}").json()
        if run["status"] in ("completed", "failed"):
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish")


def parse_sse(text: str) -> list[tuple[str, Any]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = [line for line in block.split("\n") if not line.startswith(":")]
        if not lines:
            continue
        name = next(line[7:] for line in lines if line.startswith("event: "))
        data = next(line[6:] for line in lines if line.startswith("data: "))
        events.append((name, json.loads(data)))
    return events


# ---- agents ------------------------------------------------------------------------------------------------

def test_agent_run_produces_drafts_only(client: TestClient) -> None:
    roster = client.get("/api/agents").json()
    assert [agent["key"] for agent in roster][0] == "orchestrator" and len(roster) == 8
    detail = create_patient(client)
    encounter_id = detail["encounter"]["id"]
    started = client.post("/api/agents/runs", json={"encounter_id": encounter_id, "language": "hi"}, headers=CLINICIAN)
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "running" and started.json()["language"] == "hi"
    run = wait_for_run(client, started.json()["id"])
    assert run["status"] == "completed" and run["error"] is None and run["mode"] == "offline" and run["model"] is None
    assert [step["index"] for step in run["steps"]] == list(range(9))
    assert all(step["status"] == "completed" for step in run["steps"]) and run["steps_completed"] == 9
    assert run["critic_verdict"] == "pass" and run["usage"] == {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0}
    result = run["result"]
    assert result["plan_id"] and result["discharge_summary_id"] and len(result["reminder_ids"]) == 2
    assert result["intervention_count"] > 0 and result["critic"]["verdict"] == "pass"

    # Everything the agents produced is a draft awaiting a human.
    plan = client.get(f"/api/plans/{result['plan_id']}").json()
    assert plan["source"] == "agents" and plan["status"] == "pending_review" and not plan["is_active"]
    assert plan["version"] == 2 and plan["agent_run_id"] == run["id"] and plan["critic"]["verdict"] == "pass"
    assert plan["risk_narrative"] and all(i["source"] == "agent" and i["status"] == "proposed" for i in plan["interventions"])
    assert {c["id"] for i in plan["interventions"] for c in i["citations"]} <= {c["id"] for c in plan["citations"]}
    summary = client.get(f"/api/discharge-summaries/{result['discharge_summary_id']}").json()
    assert summary["status"] == "draft" and summary["language"] == "hi" and summary["agent_run_id"] == run["id"]
    reminders = client.get("/api/reminders", params={"encounter_id": encounter_id}).json()["items"]
    assert len(reminders) == 2 and all(r["status"] == "draft" and r["auto_generated"] for r in reminders)
    encounter = client.get(f"/api/encounters/{encounter_id}").json()
    assert encounter["active_plan_id"] is None and encounter["tasks"] == []
    assert encounter["latest_agent_run"]["id"] == run["id"]
    assert {ref["target_type"] for ref in encounter["pending_reviews"]} == {"risk_flag", "plan", "discharge_summary"}
    v1 = next(p for p in client.get(f"/api/encounters/{encounter_id}/plans").json() if p["version"] == 1)
    assert v1["status"] == "superseded"
    actions = {e["action"] for e in client.get("/api/audit", params={"encounter_id": encounter_id}).json()["items"]}
    assert {"agent_run.started", "agent_run.completed", "summary.generated", "reminder.generated"} <= actions

    # SSE: a finished run replays its whole history and closes.
    stream = client.get(f"/api/agents/runs/{run['id']}/stream")
    assert stream.status_code == 200 and stream.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(stream.text)
    names = [name for name, _ in events]
    assert names[0] == "run_started" and names[-1] == "run_completed"
    assert names.count("step_started") == 9 and names.count("step_completed") == 9
    assert events[-1][1]["result"]["plan_id"] == result["plan_id"] and len(events[-1][1]["steps"]) == 9
    listing = client.get("/api/agents/runs", params={"encounter_id": encounter_id}).json()
    assert listing["total"] == 1 and listing["items"][0]["status"] == "completed"
    assert client.get("/api/agents/runs/999999/stream").status_code == 404


def test_failed_agent_run_is_recorded(client: TestClient) -> None:
    detail = create_patient(client, first_name="FailPipeline")
    started = client.post("/api/agents/runs", json={"encounter_id": detail["encounter"]["id"]})
    run = wait_for_run(client, started.json()["id"])
    assert run["status"] == "failed" and "simulated pipeline failure" in run["error"] and run["result"] is None
    events = parse_sse(client.get(f"/api/agents/runs/{run['id']}/stream").text)
    assert events[-1][0] == "run_failed"
    encounter = client.get(f"/api/encounters/{detail['encounter']['id']}").json()
    assert encounter["plan"]["version"] == 1 and encounter["discharge_summaries"] == []
    assert client.post("/api/agents/runs", json={"encounter_id": 999999}).status_code == 404
    # Closed historical encounters are analytics records: nothing new is drafted for them.
    historical = client.get("/api/patients", params={"cohort": "historical", "page_size": 1}).json()["items"][0]
    for path, body in ((f"/api/encounters/{historical['encounter_id']}/plans/regenerate", None),
                       (f"/api/encounters/{historical['encounter_id']}/discharge-summary", {}),
                       ("/api/agents/runs", {"encounter_id": historical["encounter_id"]})):
        assert client.post(path, json=body).status_code == 409, path


def test_seeded_agent_runs_exist(client: TestClient) -> None:
    runs = client.get("/api/agents/runs", params={"status": "completed", "page_size": 50}).json()
    assert runs["total"] >= 2
    seeded = client.get(f"/api/agents/runs/{runs['items'][-1]['id']}").json()
    assert seeded["force_offline"] is True and len(seeded["steps"]) == 9 and seeded["result"]["plan_id"]
    # A run from an earlier process is not in the in-memory broker: the stream is rebuilt from the database.
    events = parse_sse(client.get(f"/api/agents/runs/{seeded['id']}/stream").text)
    names = [name for name, _ in events]
    assert names[0] == "run_started" and names[-1] == "run_completed"
    assert names.count("step_started") == 9 and names.count("step_completed") == 9
    assert events[1][1]["status"] == "running" and events[1][1]["output"] is None


def test_concurrent_run_is_rejected_and_stream_follows_live(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from tests.stubs import fake_ai

    release = threading.Event()
    original = fake_ai.run_care_pipeline

    def slow_pipeline(context: Any, **kwargs: Any) -> Any:
        release.wait(timeout=10)
        return original(context, **kwargs)

    monkeypatch.setattr(fake_ai, "run_care_pipeline", slow_pipeline)
    detail = create_patient(client)
    started = client.post("/api/agents/runs", json={"encounter_id": detail["encounter"]["id"]})
    assert started.status_code == 202
    try:
        second = client.post("/api/agents/runs", json={"encounter_id": detail["encounter"]["id"]})
        assert second.status_code == 409 and second.json()["error"]["code"] == "conflict"
        threading.Timer(0.3, release.set).start()
        # Connected while the run is still in progress: the stream ends only after run_completed.
        events = parse_sse(client.get(f"/api/agents/runs/{started.json()['id']}/stream").text)
    finally:
        release.set()
    assert events[0][0] == "run_started" and events[0][1]["status"] == "running"
    assert events[-1][0] == "run_completed" and events[-1][1]["status"] == "completed"
    assert wait_for_run(client, started.json()["id"])["status"] == "completed"


# ---- knowledge base and chat ------------------------------------------------------------------------------------

def test_knowledge_base(client: TestClient) -> None:
    documents = client.get("/api/kb/documents").json()
    assert len(documents) == 3
    detail = client.get(f"/api/kb/documents/{documents[0]['doc_id']}").json()
    assert detail["content"] and detail["chunks"]
    missing = client.get("/api/kb/documents/no-such-doc")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
    search = client.get("/api/kb/search", params={"q": "home visit after prior admissions", "k": 2}).json()
    assert search["results"] and search["results"][0]["doc_id"] == "home-visit-criteria"
    assert client.get("/api/kb/search").status_code == 400
    assert client.get("/api/kb/search", params={"q": "   "}).status_code == 400


def test_chat_sessions_and_grounding(client: TestClient) -> None:
    detail = create_patient(client)
    first = client.post("/api/chat", json={"message": "When is pharmacist reconciliation required?"}).json()
    assert first["message"]["grounded"] is True and first["message"]["citations"]
    assert first["message"]["mode"] == "offline" and first["user_message"]["role"] == "user"
    assert first["used_patient_context"] is False and len(first["suggested_questions"]) == 3
    scoped = client.post("/api/chat", json={"message": "Why?", "session_id": first["session_id"],
                                           "encounter_id": detail["encounter"]["id"]}).json()
    assert scoped["used_patient_context"] is True and "Asha Kulkarni" in scoped["message"]["content"]
    session = client.get(f"/api/chat/sessions/{first['session_id']}").json()
    assert [m["role"] for m in session["messages"]] == ["user", "assistant", "user", "assistant"]
    assert session["encounter_id"] == detail["encounter"]["id"]
    ungrounded = client.post("/api/chat", json={"message": "zzz qqq"}).json()
    assert ungrounded["message"]["grounded"] is False and ungrounded["message"]["citations"] == []
    assert client.post("/api/chat", json={"message": "hi", "session_id": "nope"}).status_code == 404
    assert client.post("/api/chat", json={"message": ""}).status_code == 422
    suggestions = client.get("/api/chat/suggestions", params={"encounter_id": detail["encounter"]["id"]}).json()
    assert "Asha" in suggestions[0] and len(client.get("/api/chat/suggestions").json()) == 4


# ---- dashboard ------------------------------------------------------------------------------------------------------

def test_dashboard_kpis_and_trends(client: TestClient, db: Any) -> None:
    kpis = client.get("/api/dashboard/kpis").json()
    readmitted, total = db.execute(
        "SELECT SUM(outcome = 'readmitted_30d'), COUNT(*) FROM encounters WHERE cohort = 'historical'").fetchone()
    assert kpis["historical_discharges"] == total == 500
    assert kpis["readmission_rate"]["value"] == pytest.approx(readmitted / total, abs=1e-4)
    assert kpis["readmission_rate"]["good_direction"] == "down"
    assert kpis["active_patients"] == kpis["inpatients"] + kpis["in_followup_window"]
    assert kpis["critical_active"] <= kpis["high_risk_active"]["value"] <= kpis["active_patients"]
    assert 0 <= kpis["plan_coverage_high_risk"] <= 1 and kpis["expected_readmissions_active"] > 0
    assert kpis["pending_reviews"]["value"] == client.get("/api/reviews/stats").json()["pending_total"]
    assert kpis["agent_runs_total"] >= 2

    trends = client.get("/api/dashboard/readmission-trends").json()
    assert 1 <= len(trends["periods"]) <= 12 and trends["periods"] == sorted(trends["periods"])
    assert "synthetic" in trends["note"]
    for index, point in enumerate(trends["overall"]):
        assert point["period"] == trends["periods"][index]
        assert point["discharges"] == sum(d["points"][index]["discharges"] for d in trends["by_department"])
        assert point["readmissions"] == sum(d["points"][index]["readmissions"] for d in trends["by_department"])
        assert 0 <= point["rate"] <= 1 and 0 < point["predicted_rate"] < 1
    everything = client.get("/api/dashboard/readmission-trends", params={"months": 13}).json()
    assert sum(point["discharges"] for point in everything["overall"]) <= 500
    cardiology = client.get("/api/dashboard/readmission-trends", params={"department": "Cardiology"}).json()
    assert [d["department"] for d in cardiology["by_department"]] == ["Cardiology"]

    departments = client.get("/api/dashboard/departments").json()
    assert len(departments) == 12 and sum(d["discharges"] for d in departments) == 500
    assert sum(d["active_patients"] for d in departments) == kpis["active_patients"]
    assert sum(d["pending_reviews"] for d in departments) == kpis["pending_reviews"]["value"]


def test_dashboard_distribution_drivers_workload(client: TestClient) -> None:
    distribution = client.get("/api/dashboard/risk-distribution").json()
    assert distribution["cohort"] == "active"
    assert sum(t["count"] for t in distribution["by_tier"]) == distribution["total"]
    assert sum(b["count"] for b in distribution["histogram"]) == distribution["total"]
    assert sum(d["low"] + d["moderate"] + d["high"] + d["critical"] for d in distribution["by_department"]) == distribution["total"]
    historical = client.get("/api/dashboard/risk-distribution", params={"cohort": "historical"}).json()
    assert historical["total"] == 500
    assert client.get("/api/dashboard/risk-distribution", params={"cohort": "x"}).status_code == 400

    drivers = client.get("/api/dashboard/top-drivers", params={"limit": 5}).json()
    assert 1 <= len(drivers) <= 5
    counts = [driver["patients"] for driver in drivers]
    assert counts == sorted(counts, reverse=True) and all(0 < d["share_pct"] <= 100 for d in drivers)
    assert all(d["avg_contribution"] > 0 for d in drivers)

    effectiveness = client.get("/api/dashboard/intervention-effectiveness").json()
    assert len(effectiveness["rows"]) == 15 and "SYNTHETIC" in effectiveness["note"]
    assert effectiveness["totals"]["completed"] == sum(row["completed"] for row in effectiveness["rows"])
    assert any(row["n_with"] > 0 and row["readmit_rate_with"] is not None for row in effectiveness["rows"])
    assert any(row["clinician_acceptance_rate"] is not None for row in effectiveness["rows"])

    workload = client.get("/api/dashboard/coordinator-workload").json()
    assert len(workload) == 5 and all(w["coordinator"]["role"] == "coordinator" for w in workload)
    assert sum(w["assigned_patients"] for w in workload) > 0


def test_capacity_estimate_and_simulation(client: TestClient) -> None:
    estimate = client.get("/api/capacity/estimate").json()
    params = estimate["params"]
    assert params["horizon_days"] == 30 and params["coverage"] == 0.8 and params["relative_risk_reduction"] == 0.2
    assert params["target_tiers"] == ["high", "critical"] and estimate["assumptions"]
    scenario = estimate["scenario"]
    targeted_baseline = sum(t["baseline_readmissions"] for t in estimate["by_tier"] if t["tier"] in ("high", "critical"))
    assert scenario["readmissions_avoided"] == pytest.approx(0.8 * 0.2 * targeted_baseline, abs=0.02)
    assert scenario["bed_days_avoided"] == pytest.approx(
        scenario["readmissions_avoided"] * params["avg_readmission_los_days"], abs=0.2)
    assert scenario["programme_cost"] == pytest.approx(0.8 * estimate["targeted_patients"] * 150, abs=0.01)
    assert scenario["net_savings"] == pytest.approx(scenario["cost_avoided"] - scenario["programme_cost"], abs=0.02)
    assert scenario["expected_readmissions"] == pytest.approx(
        estimate["baseline_readmissions"] - scenario["readmissions_avoided"], abs=0.02)
    assert sum(d["patients"] for d in estimate["by_department"]) == estimate["patients_in_scope"]
    assert [point["coverage"] for point in estimate["sensitivity"]] == [i / 10 for i in range(11)]
    assert estimate["sensitivity"][8]["readmissions_avoided"] == pytest.approx(scenario["readmissions_avoided"], abs=0.02)
    assert estimate["current_plans"]["patients_with_active_plan"] > 0
    assert estimate["current_plans"]["readmissions_avoided"] > 0

    simulated = client.post("/api/capacity/simulate", json={
        "horizon_days": 90, "coverage": 1.0, "relative_risk_reduction": 0.25,
        "target_tiers": ["moderate", "high", "critical"], "intervention_cost_per_patient": 0}).json()
    assert simulated["params"]["horizon_days"] == 90 and simulated["scenario"]["roi"] is None
    assert simulated["baseline_readmissions"] == pytest.approx(3 * estimate["baseline_readmissions"], abs=0.05)
    assert simulated["scenario"]["readmissions_avoided"] > 3 * scenario["readmissions_avoided"]
    one = client.post("/api/capacity/simulate", json={"department": "Cardiology"}).json()
    assert [d["department"] for d in one["by_department"]] == ["Cardiology"]
    invalid = client.post("/api/capacity/simulate", json={"coverage": 1.5, "horizon_days": 2})
    assert invalid.status_code == 422 and set(invalid.json()["error"]["details"]["fields"]) == {"coverage", "horizon_days"}


def test_audit_log_filters(client: TestClient) -> None:
    create_patient(client)
    page = client.get("/api/audit", params={"page_size": 5}).json()
    assert len(page["items"]) == 5 and page["total"] > 100
    stamps = [entry["at"] for entry in page["items"]]
    assert stamps == sorted(stamps, reverse=True)
    by_actor = client.get("/api/audit", params={"actor_id": 6, "page_size": 50}, headers=COORDINATOR).json()
    assert all(entry["actor_id"] == 6 for entry in by_actor["items"])
    reviewed = client.get("/api/audit", params={"action": "risk.reviewed,plan.reviewed", "page_size": 50}).json()
    assert reviewed["total"] > 0 and {e["action"] for e in reviewed["items"]} <= {"risk.reviewed", "plan.reviewed"}
    assert all(entry["actor_role"] in ("clinician", "coordinator") for entry in reviewed["items"])
    system = client.get("/api/audit", params={"action": "risk.scored", "q": "tier"}).json()
    assert system["total"] > 0
    assert client.get("/api/audit", params={"from": "not-a-date"}).status_code == 400
    future = client.get("/api/audit", params={"from": "2999-01-01T00:00:00Z"}).json()
    assert future["total"] == 0
