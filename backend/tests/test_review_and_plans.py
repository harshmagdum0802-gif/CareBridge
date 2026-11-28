"""Clinician-in-the-loop: the mandatory review rule, the plan / risk-flag state machines, audit."""
from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.services import plans, worklist
from tests.conftest import CLINICIAN, COORDINATOR, LOW_RISK_FEATURES, PHARMACIST, create_patient


def review(client: TestClient, headers: dict[str, str], **body: Any) -> Any:
    return client.post("/api/reviews", json=body, headers=headers)


def test_high_risk_plan_needs_a_clinician(client: TestClient) -> None:
    detail = create_patient(client)
    plan_id = detail["plan"]["id"]
    for headers in (COORDINATOR, PHARMACIST):
        denied = review(client, headers, target_type="plan", target_id=plan_id, decision="approve")
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "forbidden"
    still = client.get(f"/api/plans/{plan_id}").json()
    assert still["status"] == "pending_review" and still["is_active"] is False
    assert client.get("/api/followups", params={"encounter_id": detail["encounter"]["id"]}).json()["total"] == 0

    approved = review(client, CLINICIAN, target_type="plan", target_id=plan_id, decision="approve", notes="Agreed")
    assert approved.status_code == 201, approved.text
    body = approved.json()
    assert body["new_status"] == "approved" and body["review"]["reviewer"]["role"] == "clinician"
    assert len(body["created_task_ids"]) >= len(detail["plan"]["interventions"])
    assert [ref["target_type"] for ref in body["remaining_pending"]] == ["risk_flag"]
    after = client.get(f"/api/encounters/{detail['encounter']['id']}").json()
    assert after["active_plan_id"] == plan_id and after["plan"]["is_active"]
    assert all(item["status"] == "approved" for item in after["plan"]["interventions"])
    assert len(after["tasks"]) == len(body["created_task_ids"])
    assert all(task["status"] == "pending" and task["intervention_id"] for task in after["tasks"])
    again = review(client, CLINICIAN, target_type="plan", target_id=plan_id, decision="approve")
    assert again.status_code == 409 and again.json()["error"]["code"] == "conflict"


def test_interventions_cannot_bypass_review(client: TestClient) -> None:
    detail = create_patient(client)
    intervention = detail["plan"]["interventions"][0]
    for status in ("approved", "in_progress", "completed"):
        response = client.patch(f"/api/interventions/{intervention['id']}", json={"status": status}, headers=CLINICIAN)
        assert response.status_code == 409, status
    # Editing and extending a draft is allowed; everything stays "proposed".
    edited = client.patch(f"/api/interventions/{intervention['id']}", json={"priority": "urgent", "due_in_days": 1})
    assert edited.status_code == 200 and edited.json()["priority"] == "urgent" and edited.json()["status"] == "proposed"
    added = client.post(f"/api/plans/{detail['plan']['id']}/interventions", json={"type": "telemonitoring"},
                        headers=COORDINATOR)
    assert added.status_code == 201 and added.json()["status"] == "proposed" and added.json()["source"] == "clinician"
    assert client.post(f"/api/plans/{detail['plan']['id']}/interventions", json={"type": "nope"}).status_code == 422
    assert client.delete(f"/api/interventions/{added.json()['id']}").status_code == 204
    assert client.get("/api/followups", params={"encounter_id": detail["encounter"]["id"]}).json()["total"] == 0


def test_modify_and_reject_plan(client: TestClient) -> None:
    detail = create_patient(client)
    plan = detail["plan"]
    keep = plan["interventions"][0]
    missing = review(client, CLINICIAN, target_type="plan", target_id=plan["id"], decision="modify")
    assert missing.status_code == 422 and "modifications.interventions" in missing.json()["error"]["details"]["fields"]
    modified = review(client, CLINICIAN, target_type="plan", target_id=plan["id"], decision="modify",
                      notes="Daughter stays with her", modifications={"interventions": [
                          {"id": keep["id"], "type": keep["type"], "priority": "urgent"},
                          {"type": "telemonitoring", "priority": "high"},
                          {"type": "custom", "title": "Call the daughter", "due_in_days": 2}]})
    assert modified.status_code == 201, modified.text
    assert modified.json()["new_status"] == "modified"
    after = client.get(f"/api/plans/{plan['id']}").json()
    by_status: dict[str, list[str]] = {}
    for item in after["interventions"]:
        by_status.setdefault(item["status"], []).append(item["type"])
    assert sorted(by_status["approved"]) == sorted([keep["type"], "telemonitoring", "custom"])
    assert len(by_status["rejected"]) == len(plan["interventions"]) - 1
    assert after["is_active"] and after["reviewed_by"]["id"] == 1 and after["review_notes"] == "Daughter stays with her"
    tasks = client.get("/api/followups", params={"encounter_id": detail["encounter"]["id"], "page_size": 100}).json()
    assert {task["type"] for task in tasks["items"]} <= {keep["type"], "telemonitoring", "custom"}

    # Active plan: delete is refused, cancelling cancels the tasks; a clinician can add (tasks created).
    active_item = next(item for item in after["interventions"] if item["type"] == "telemonitoring")
    assert client.delete(f"/api/interventions/{active_item['id']}").status_code == 409
    cancelled = client.patch(f"/api/interventions/{active_item['id']}", json={"status": "cancelled"}, headers=CLINICIAN)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    denied = client.post(f"/api/plans/{plan['id']}/interventions", json={"type": "home_visit"}, headers=COORDINATOR)
    assert denied.status_code == 403                          # high-risk patient: clinician only
    added = client.post(f"/api/plans/{plan['id']}/interventions", json={"type": "home_visit"}, headers=CLINICIAN)
    assert added.status_code == 201 and added.json()["status"] == "approved" and added.json()["tasks_total"] == 1

    # A regenerated version waits for review while the reviewed plan stays in force; then it is rejected.
    regenerated = client.post(f"/api/encounters/{detail['encounter']['id']}/plans/regenerate", headers=CLINICIAN)
    assert regenerated.status_code == 201
    new_plan = regenerated.json()
    assert new_plan["version"] == 2 and new_plan["status"] == "pending_review" and new_plan["is_current"]
    encounter = client.get(f"/api/encounters/{detail['encounter']['id']}").json()
    assert encounter["plan"]["id"] == new_plan["id"] and encounter["active_plan_id"] == plan["id"]
    no_notes = review(client, CLINICIAN, target_type="plan", target_id=new_plan["id"], decision="reject")
    assert no_notes.status_code == 422
    rejected = review(client, CLINICIAN, target_type="plan", target_id=new_plan["id"], decision="reject", notes="Redo")
    assert rejected.json()["new_status"] == "rejected" and rejected.json()["created_task_ids"] == []
    assert client.get(f"/api/encounters/{detail['encounter']['id']}").json()["active_plan_id"] == plan["id"]


def test_new_approved_plan_supersedes_the_old_one(client: TestClient) -> None:
    detail = create_patient(client)
    encounter_id = detail["encounter"]["id"]
    first = review(client, CLINICIAN, target_type="plan", target_id=detail["plan"]["id"], decision="approve").json()
    second_plan = client.post(f"/api/encounters/{encounter_id}/plans/regenerate", headers=CLINICIAN).json()
    second = review(client, CLINICIAN, target_type="plan", target_id=second_plan["id"], decision="approve").json()
    assert sorted(second["cancelled_task_ids"]) == sorted(first["created_task_ids"])
    versions = {plan["version"]: plan["status"] for plan in client.get(f"/api/encounters/{encounter_id}/plans").json()}
    assert versions == {1: "superseded", 2: "approved"}


def test_risk_flag_state_machine(client: TestClient) -> None:
    detail = create_patient(client)
    assessment_id = detail["risk"]["id"]
    assert review(client, COORDINATOR, target_type="risk_flag", target_id=assessment_id,
                  decision="approve").status_code == 403
    assert review(client, CLINICIAN, target_type="risk_flag", target_id=assessment_id,
                  decision="modify").status_code == 422           # override tier required
    assert review(client, CLINICIAN, target_type="risk_flag", target_id=assessment_id,
                  decision="reject").status_code == 422           # notes required
    confirmed = review(client, CLINICIAN, target_type="risk_flag", target_id=assessment_id, decision="approve").json()
    assert confirmed["new_status"] == "confirmed" and confirmed["effective_tier"] == detail["risk"]["tier"]
    dismissed = review(client, CLINICIAN, target_type="risk_flag", target_id=assessment_id, decision="reject",
                       notes="Planned admissions").json()
    assert dismissed["new_status"] == "dismissed" and dismissed["effective_tier"] == "moderate"
    risk = client.get(f"/api/encounters/{detail['encounter']['id']}/risk").json()
    assert risk["tier"] == detail["risk"]["tier"] and risk["effective_tier"] == "moderate"
    assert risk["reviewed_by"]["id"] == 1 and risk["review_notes"] == "Planned admissions"
    history = client.get("/api/reviews", params={"encounter_id": detail["encounter"]["id"]}).json()
    assert [item["decision"] for item in history["items"]] == ["reject", "approve"]
    # A stale assessment cannot be reviewed.
    client.post(f"/api/encounters/{detail['encounter']['id']}/rescore")
    assert review(client, CLINICIAN, target_type="risk_flag", target_id=assessment_id,
                  decision="approve").status_code == 409


def test_low_risk_plan_and_escalation(client: TestClient) -> None:
    detail = create_patient(client, LOW_RISK_FEATURES, first_name="Low", last_name="Risk", age=50, gender="Male")
    assessment_id, plan_id = detail["risk"]["id"], detail["plan"]["id"]
    assert detail["pending_reviews"] == []
    assert review(client, CLINICIAN, target_type="risk_flag", target_id=assessment_id,
                  decision="approve").status_code == 409           # nothing to confirm
    assert review(client, PHARMACIST, target_type="plan", target_id=plan_id, decision="approve").status_code == 403
    # A clinician escalates the patient: from now on the plan needs a clinician.
    escalated = review(client, CLINICIAN, target_type="risk_flag", target_id=assessment_id, decision="modify",
                       modifications={"override_tier": "high"}, notes="Frail, lives alone").json()
    assert escalated["new_status"] == "overridden" and escalated["effective_tier"] == "high"
    assert client.get(f"/api/plans/{plan_id}").json()["status"] == "pending_review"
    assert review(client, COORDINATOR, target_type="plan", target_id=plan_id, decision="approve").status_code == 403
    assert review(client, CLINICIAN, target_type="plan", target_id=plan_id, decision="approve").status_code == 201


def test_coordinator_may_approve_low_risk_plan(client: TestClient) -> None:
    detail = create_patient(client, LOW_RISK_FEATURES, first_name="Low", last_name="Risk", age=50, gender="Male")
    approved = review(client, COORDINATOR, target_type="plan", target_id=detail["plan"]["id"], decision="approve")
    assert approved.status_code == 201 and approved.json()["review"]["reviewer"]["role"] == "coordinator"


def test_review_queue_stats_and_audit(client: TestClient) -> None:
    detail = create_patient(client)
    encounter_id = detail["encounter"]["id"]
    queue = client.get("/api/reviews/queue", params={"page_size": 200}).json()
    assert queue["total"] >= 1
    item = next(entry for entry in queue["items"] if entry["encounter_id"] == encounter_id)
    assert {ref["target_type"] for ref in item["pending"]} == {"risk_flag", "plan"}
    assert item["can_review"] is True and item["waiting_hours"] is not None and item["risk"]["drivers"]
    assert item["plan"]["id"] == detail["plan"]["id"] and item["patient"]["id"] == detail["patient"]["id"]
    scores = [entry["priority_score"] for entry in queue["items"]]
    assert scores == sorted(scores, reverse=True)
    as_coordinator = client.get("/api/reviews/queue", params={"page_size": 200}, headers=COORDINATOR).json()
    assert next(e for e in as_coordinator["items"] if e["encounter_id"] == encounter_id)["can_review"] is False
    only_plans = client.get("/api/reviews/queue", params={"target_type": "discharge_summary"}).json()
    assert all(any(ref["target_type"] == "discharge_summary" for ref in e["pending"]) for e in only_plans["items"])

    before = client.get("/api/reviews/stats").json()
    assert before["pending_total"] == (before["pending_risk_flags"] + before["pending_plans"] + before["pending_summaries"])
    assert sum(before["pending_by_tier"].values()) == before["pending_total"]
    review(client, CLINICIAN, target_type="plan", target_id=detail["plan"]["id"], decision="approve")
    after = client.get("/api/reviews/stats").json()
    assert after["pending_plans"] == before["pending_plans"] - 1 and after["reviewed_today"] >= 1
    assert after["median_turnaround_hours"] is not None

    entries = client.get("/api/audit", params={"encounter_id": encounter_id, "action": "plan.*"}).json()["items"]
    assert [entry["action"] for entry in entries] == ["plan.reviewed", "plan.generated"]
    reviewed = entries[0]
    assert reviewed["actor_id"] == 1 and reviewed["actor_role"] == "clinician"
    assert reviewed["details"]["before"]["status"] == "pending_review" and reviewed["details"]["after"]["status"] == "approved"
    assert reviewed["patient_name"] == "Asha Kulkarni"
    assert "plan.reviewed" in client.get("/api/audit/actions").json()
    tasks = client.get("/api/audit", params={"encounter_id": encounter_id, "action": "task.created"}).json()
    assert tasks["total"] >= 4


def test_unify_citations_rewrites_local_ids() -> None:
    header = {"rationale": "Why [C1]."}
    first = {"rationale": "First [C1]."}
    second = {"rationale": "Second [C1] and again [C2]."}
    blocks = [
        {"target": header, "text_keys": ["rationale"], "citations": [{"id": "C1", "chunk_id": "a#1"}]},
        {"target": first, "text_keys": ["rationale"], "citations": [{"id": "C1", "chunk_id": "b#1"}]},
        {"target": second, "text_keys": ["rationale"],
         "citations": [{"id": "C1", "chunk_id": "c#1"}, {"id": "C2", "chunk_id": "a#1"}]},
    ]
    union = plans.unify_citations(blocks)
    assert [(c["id"], c["chunk_id"]) for c in union] == [("C1", "a#1"), ("C2", "b#1"), ("C3", "c#1")]
    assert first["rationale"] == "First [C2]." and second["rationale"] == "Second [C3] and again [C1]."
    assert [c["id"] for c in blocks[2]["citations"]] == ["C3", "C1"]


def test_priority_formula() -> None:
    base = {"risk_percentile": 90.0, "status": "inpatient", "days_to_discharge": 1, "days_since_discharge": None,
            "flag_pending": True, "plan_pending": False, "overdue_tasks": 3, "coordinator_id": None}
    score, reasons = worklist.priority(base)
    assert score == min(100, round(0.7 * 90 + 12 + 8 + 10 + 3)) == 96
    assert len(reasons) == 5 and "Awaiting clinician review" in reasons and "No coordinator assigned" in reasons
    quiet = {**base, "risk_percentile": 20.0, "days_to_discharge": 3, "flag_pending": False, "overdue_tasks": 0,
             "coordinator_id": 5}
    assert worklist.priority(quiet) == (14, [])
    discharged = {**quiet, "status": "discharged", "days_to_discharge": None, "days_since_discharge": 10}
    assert worklist.priority(discharged)[0] == 14 + 5
