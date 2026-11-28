"""Worklist, follow-up tracking, reminders (simulated send), discharge summaries."""
from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import CLINICIAN, COORDINATOR, create_patient


def approve_plan(client: TestClient, detail: dict[str, Any]) -> list[int]:
    response = client.post("/api/reviews", headers=CLINICIAN, json={
        "target_type": "plan", "target_id": detail["plan"]["id"], "decision": "approve"})
    assert response.status_code == 201, response.text
    return response.json()["created_task_ids"]


# ---- worklist ---------------------------------------------------------------------------------------------

def test_worklist_is_prioritised_and_explained(client: TestClient) -> None:
    worklist = client.get("/api/worklist", params={"page_size": 200}).json()
    items, summary = worklist["items"], worklist["summary"]
    assert summary["total"] == worklist["total"] == len(items) >= 100
    assert summary["pre_discharge"] + summary["post_discharge"] == summary["total"]
    assert sum(summary["by_tier"].values()) == summary["total"]
    scores = [item["priority_score"] for item in items]
    assert scores == sorted(scores, reverse=True) and all(0 <= score <= 100 for score in scores)
    top = items[0]
    assert top["priority_reasons"] and top["risk"]["effective_tier"] in ("high", "critical")
    assert 1 <= len(top["top_drivers"]) <= 3 and all(d["direction"] == "increases" for d in top["top_drivers"])
    assert 1 <= len(top["suggested_interventions"]) <= 4
    for item in items:
        assert (item["stage"] == "pre_discharge") == (item["status"] == "inpatient")
        if item["status"] == "inpatient":
            assert item["days_to_discharge"] is not None and item["days_since_discharge"] is None
        else:
            assert 0 <= item["days_since_discharge"] <= 30
        if item["risk"]["review_status"] == "pending" or item["plan_status"] == "pending_review":
            assert "Awaiting clinician review" in item["priority_reasons"] and item["pending_reviews"] >= 1
        if item["coordinator"] is None:
            assert "No coordinator assigned" in item["priority_reasons"]


def test_worklist_filters_assign_and_export(client: TestClient) -> None:
    pending = client.get("/api/worklist", params={"review": "pending", "stage": "pre_discharge", "page_size": 200}).json()
    assert pending["total"] > 0
    assert all(item["pending_reviews"] > 0 and item["stage"] == "pre_discharge" for item in pending["items"])
    high = client.get("/api/worklist", params={"tier": "high,critical", "sort": "risk", "page_size": 200}).json()
    assert all(item["risk"]["effective_tier"] in ("high", "critical") for item in high["items"])
    risks = [item["risk"]["probability"] for item in high["items"]]
    assert risks == sorted(risks, reverse=True)
    overdue = client.get("/api/worklist", params={"overdue_only": "true", "page_size": 200}).json()
    assert all(item["overdue_tasks"] > 0 for item in overdue["items"])
    assert client.get("/api/worklist", params={"stage": "nonsense"}).status_code == 400

    unassigned = client.get("/api/worklist", params={"coordinator_id": "none", "page_size": 200}).json()
    assert unassigned["total"] > 0 and unassigned["summary"]["unassigned"] == unassigned["total"]
    ids = [item["encounter_id"] for item in unassigned["items"][:3]]
    assert client.post("/api/worklist/assign", json={"encounter_ids": ids, "coordinator_id": 1}).status_code == 422
    assigned = client.post("/api/worklist/assign", json={"encounter_ids": ids, "coordinator_id": 6}, headers=COORDINATOR)
    assert assigned.status_code == 200 and assigned.json() == {
        "updated": 3, "coordinator": {"id": 6, "name": "Priya Nair", "role": "coordinator", "initials": "PN"}}
    mine = client.get("/api/worklist", params={"coordinator_id": "me", "page_size": 200}, headers=COORDINATOR).json()
    assert set(ids) <= {item["encounter_id"] for item in mine["items"]}
    assert client.get("/api/audit", params={"encounter_id": ids[0], "action": "encounter.assigned"}).json()["total"] == 1

    export = client.get("/api/worklist/export", params={"tier": "critical"})
    assert export.status_code == 200 and export.headers["content-type"].startswith("text/csv")
    lines = export.text.strip().split("\n")
    assert lines[0].startswith("priority_score,mrn,name")
    assert len(lines) - 1 == client.get("/api/worklist", params={"tier": "critical"}).json()["total"]


# ---- follow-ups --------------------------------------------------------------------------------------------

def test_followup_lifecycle(client: TestClient) -> None:
    detail = create_patient(client)
    encounter_id = detail["encounter"]["id"]
    task_ids = approve_plan(client, detail)
    listing = client.get("/api/followups", params={"encounter_id": encounter_id, "page_size": 100}).json()
    assert listing["total"] == len(task_ids) and "by_status" in listing["summary"]
    due = [task["due_at"] for task in listing["items"]]
    assert due == sorted(due)
    task = listing["items"][0]
    assert task["patient_name"] == "Asha Kulkarni" and task["effective_tier"] in ("high", "critical")

    no_outcome = client.patch(f"/api/followups/{task['id']}", json={"status": "completed"})
    assert no_outcome.status_code == 422 and "outcome" in no_outcome.json()["error"]["details"]["fields"]
    started = client.patch(f"/api/followups/{task['id']}", json={"status": "in_progress"}, headers=COORDINATOR).json()
    assert started["status"] == "in_progress"
    intervention = client.get(f"/api/plans/{detail['plan']['id']}").json()
    linked = next(item for item in intervention["interventions"] if item["id"] == task["intervention_id"])
    assert linked["status"] == "in_progress"
    done = client.patch(f"/api/followups/{task['id']}", headers=COORDINATOR, json={
        "status": "completed", "outcome": "reached_stable", "outcome_notes": "All well"}).json()
    assert done["status"] == "completed" and done["completed_by"]["id"] == 6 and done["completed_at"]
    assert client.patch(f"/api/followups/{task['id']}", json={"status": "pending"}).status_code == 409

    # no_answer: stays pending, attempt counted, due date pushed; the third attempt is "missed".
    second = listing["items"][1]
    for attempt in (1, 2):
        retried = client.patch(f"/api/followups/{second['id']}", json={"outcome": "no_answer"}).json()
        assert retried["status"] == "pending" and retried["attempts"] == attempt
        assert retried["due_at"] > second["due_at"]
    missed = client.patch(f"/api/followups/{second['id']}", json={"outcome": "no_answer"}).json()
    assert missed["status"] == "missed" and missed["attempts"] == 3

    # escalation creates a task for the attending clinician, due today
    third = listing["items"][2]
    client.patch(f"/api/followups/{third['id']}", json={"status": "completed", "outcome": "escalated_to_clinician",
                                                         "outcome_notes": "Breathless"})
    after = client.get("/api/followups", params={"encounter_id": encounter_id, "owner_role": "clinician",
                                                 "type": "custom"}).json()
    assert after["total"] == 1 and after["items"][0]["assigned_to"]["role"] == "clinician"
    assert "Breathless" in after["items"][0]["description"]

    # manual task + readmission outcome closes the encounter and cancels what is left
    created = client.post("/api/followups", headers=COORDINATOR, json={
        "encounter_id": encounter_id, "title": "Check glucose log", "due_at": "2030-01-05T10:00:00Z"})
    assert created.status_code == 201 and created.json()["type"] == "custom"
    client.patch(f"/api/followups/{created.json()['id']}", json={"status": "completed", "outcome": "readmitted"})
    encounter = client.get(f"/api/encounters/{encounter_id}").json()
    assert encounter["encounter"]["outcome"] == "readmitted_30d"
    assert all(item["status"] in ("completed", "missed", "cancelled") for item in encounter["tasks"])
    assert client.post("/api/followups", json={"encounter_id": encounter_id, "title": "x", "due_at": "soon"}).status_code == 422


def test_followup_summary_and_filters(client: TestClient) -> None:
    summary = client.get("/api/followups/summary").json()
    assert summary["open"] == summary["by_status"]["pending"] + summary["by_status"]["in_progress"]
    assert summary["overdue"] <= summary["open"] and summary["by_status"]["completed"] > 0
    assert sum(summary["by_outcome"].values()) > 0
    assert summary["completion_rate_30d"] is None or 0 <= summary["completion_rate_30d"] <= 1
    overdue = client.get("/api/followups", params={"overdue": "true", "page_size": 200}).json()
    assert overdue["total"] == summary["overdue"]
    assert all(task["is_overdue"] and task["status"] in ("pending", "in_progress") for task in overdue["items"])
    completed = client.get("/api/followups", params={"status": "completed", "page_size": 5}).json()
    assert all(task["status"] == "completed" and task["outcome"] for task in completed["items"])
    mine = client.get("/api/followups/summary", params={"assigned_to": "me"}, headers=COORDINATOR).json()
    assert mine["open"] <= summary["open"]
    assert client.get("/api/followups/999999").status_code == 404


# ---- discharge summaries and reminders ------------------------------------------------------------------------

def test_discharge_summary_review_and_release(client: TestClient) -> None:
    detail = create_patient(client)
    encounter_id = detail["encounter"]["id"]
    generated = client.post(f"/api/encounters/{encounter_id}/discharge-summary", json={}, headers=COORDINATOR)
    assert generated.status_code == 201
    summary = generated.json()
    assert summary["language"] == "mr" and summary["status"] == "draft" and summary["version"] == 1   # preferred language
    assert len(summary["content"]["sections"]) == 7 and summary["content"]["mode"] == "offline"
    assert summary["content"]["translation_method"] == "template_phrasebook"

    # Not approved yet: cannot be released to the patient; the printable text is watermarked.
    blocked = client.post("/api/reminders/generate", json={
        "encounter_id": encounter_id, "channel": "whatsapp", "purpose": "discharge_instructions", "language": "mr"})
    assert blocked.status_code == 409
    text = client.get(f"/api/discharge-summaries/{summary['id']}/text")
    assert text.status_code == 200 and "NOT REVIEWED BY A CLINICIAN" in text.text

    edited = client.patch(f"/api/discharge-summaries/{summary['id']}", json={
        "greeting": "Dear Asha tai,",
        "sections": [{"key": "warning_signs", "heading": "Call us if", "body": "", "items": ["Short of breath"]}]}).json()
    assert edited["edited"] is True and edited["content"]["greeting"] == "Dear Asha tai,"
    assert edited["content"]["warning_signs"] == ["Short of breath"] and len(edited["content"]["sections"]) == 7
    assert "Dear Asha tai," in edited["content"]["plain_text"]
    assert client.patch(f"/api/discharge-summaries/{summary['id']}", json={
        "sections": [{"key": "bogus", "heading": "x", "body": "", "items": []}]}).status_code == 422

    denied = client.post("/api/reviews", headers=COORDINATOR, json={
        "target_type": "discharge_summary", "target_id": summary["id"], "decision": "approve"})
    assert denied.status_code == 403
    approved = client.post("/api/reviews", headers=CLINICIAN, json={
        "target_type": "discharge_summary", "target_id": summary["id"], "decision": "modify",
        "modifications": {"title": "Your plan for going home"}})
    assert approved.status_code == 201 and approved.json()["new_status"] == "approved"
    final = client.get(f"/api/discharge-summaries/{summary['id']}").json()
    assert final["status"] == "approved" and final["content"]["title"] == "Your plan for going home"
    assert "NOT REVIEWED" not in client.get(f"/api/discharge-summaries/{summary['id']}/text").text
    assert client.patch(f"/api/discharge-summaries/{summary['id']}", json={"title": "x"}).status_code == 409

    released = client.post("/api/reminders/generate", headers=COORDINATOR, json={
        "encounter_id": encounter_id, "channel": "whatsapp", "purpose": "discharge_instructions", "language": "mr"})
    assert released.status_code == 201 and released.json()["status"] == "draft"

    # A new version supersedes the approved one in the same language only.
    english = client.post(f"/api/encounters/{encounter_id}/discharge-summary", json={"language": "en"}).json()
    second = client.post(f"/api/encounters/{encounter_id}/discharge-summary", json={"language": "mr"}).json()
    assert english["version"] == 1 and second["version"] == 2
    current = client.get(f"/api/encounters/{encounter_id}/discharge-summary").json()
    assert {(item["language"], item["version"], item["status"]) for item in current} == {
        ("en", 1, "draft"), ("mr", 2, "draft")}
    everything = client.get(f"/api/encounters/{encounter_id}/discharge-summary", params={"include_history": "true"}).json()
    assert {item["status"] for item in everything if item["language"] == "mr"} == {"superseded", "draft"}
    send = client.post(f"/api/reminders/{released.json()['id']}/send")
    assert send.status_code == 409                               # the approved Marathi version was superseded


def test_reminder_lifecycle_is_simulated_and_audited(client: TestClient) -> None:
    detail = create_patient(client)
    encounter_id = detail["encounter"]["id"]
    task_ids = approve_plan(client, detail)
    created = client.post("/api/reminders/generate", headers=COORDINATOR, json={
        "encounter_id": encounter_id, "channel": "sms", "purpose": "followup_call_notice", "task_id": task_ids[0]})
    assert created.status_code == 201
    reminder = created.json()
    assert reminder["status"] == "draft" and reminder["language"] == "mr" and reminder["mode"] == "offline"
    assert reminder["recipient"] == detail["patient"]["phone"] and reminder["task_title"]
    assert reminder["created_by"]["id"] == 6 and reminder["auto_generated"] is False

    scheduled = client.patch(f"/api/reminders/{reminder['id']}", json={
        "body": "Edited text", "scheduled_for": "2030-01-01T09:00:00Z"}).json()
    assert scheduled["status"] == "scheduled" and scheduled["body"] == "Edited text"
    back = client.patch(f"/api/reminders/{reminder['id']}", json={"scheduled_for": None}).json()
    assert back["status"] == "draft" and back["scheduled_for"] is None
    sent = client.post(f"/api/reminders/{reminder['id']}/send", headers=COORDINATOR).json()
    assert sent["status"] == "sent" and sent["delivery_status"] == "simulated_delivered"
    assert sent["provider_message_id"].startswith("SIM-") and sent["sent_by"]["id"] == 6
    assert client.post(f"/api/reminders/{reminder['id']}/send").status_code == 409
    assert client.patch(f"/api/reminders/{reminder['id']}", json={"body": "x"}).status_code == 409
    log = client.get("/api/audit", params={"encounter_id": encounter_id, "action": "reminder.*"}).json()["items"]
    assert [entry["action"] for entry in log] == ["reminder.sent", "reminder.updated", "reminder.updated", "reminder.generated"]

    email = client.post("/api/reminders/generate", json={
        "encounter_id": encounter_id, "channel": "email", "purpose": "wellness_check", "language": "en"}).json()
    assert email["recipient"] == detail["patient"]["email"] and email["subject"]
    cancelled = client.patch(f"/api/reminders/{email['id']}", json={"status": "cancelled"}).json()
    assert cancelled["status"] == "cancelled"
    listing = client.get("/api/reminders", params={"encounter_id": encounter_id, "status": "sent"}).json()
    assert listing["total"] == 1
    stats = client.get("/api/reminders/stats").json()
    assert stats["sent_total"] >= 1 and stats["by_channel"]["sms"] >= 1 and set(stats["by_language"]) == {
        "en", "hi", "mr", "ta", "te", "bn", "es"}


def test_run_due_only_creates_drafts(client: TestClient) -> None:
    detail = create_patient(client, status="discharged")
    approve_plan(client, detail)
    first = client.post("/api/reminders/run-due", json={"within_hours": 72}, headers=COORDINATOR)
    assert first.status_code == 200
    result = first.json()
    assert result["generated"] >= 1 and len(result["reminders"]) == result["generated"]
    assert all(r["status"] == "draft" and r["auto_generated"] and r["task_id"] for r in result["reminders"])
    again = client.post("/api/reminders/run-due", json={"within_hours": 72}).json()
    assert again["generated"] == 0 and again["skipped"] >= result["generated"]
