"""API contract sections 5 to 10: worklist, plans and interventions, reviews, follow-ups,
reminders, discharge summaries."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import Response

from app.api import schemas
from app.api.deps import Conn, Paging, User, multi
from app.common import catalog
from app.services import followups, plans, records, reminders, reviews, summaries, worklist

router = APIRouter()


# ---- 5. worklist -------------------------------------------------------------------------------------------

def _worklist_filters(tier: str | None, department: str | None, stage: str | None, coordinator_id: str | None,
                      review: str | None, plan_status: str | None, overdue_only: bool, q: str | None,
                      sort: str, order: str | None) -> dict[str, Any]:
    return {"tiers": multi(tier), "departments": multi(department), "stage": stage, "coordinator_id": coordinator_id,
            "review": review, "plan_statuses": multi(plan_status), "overdue_only": overdue_only, "q": q,
            "sort": sort, "order": order}


@router.get("/worklist", tags=["worklist"])
def get_worklist(
    conn: Conn, user: User, paging: Paging, tier: str | None = None, department: str | None = None,
    stage: str | None = None, coordinator_id: str | None = None, review: str | None = None,
    plan_status: str | None = None, overdue_only: bool = False, q: str | None = None, sort: str = "priority",
    order: str | None = None,
) -> dict[str, Any]:
    filters = _worklist_filters(tier, department, stage, coordinator_id, review, plan_status, overdue_only, q, sort, order)
    return worklist.get_worklist(conn, user, filters, paging.page, paging.page_size)


@router.post("/worklist/assign", tags=["worklist"])
def assign(conn: Conn, user: User, body: schemas.AssignRequest) -> dict[str, Any]:
    return worklist.assign(conn, user, body.encounter_ids, body.coordinator_id)


@router.get("/worklist/export", tags=["worklist"])
def export_worklist(
    conn: Conn, user: User, tier: str | None = None, department: str | None = None, stage: str | None = None,
    coordinator_id: str | None = None, review: str | None = None, plan_status: str | None = None,
    overdue_only: bool = False, q: str | None = None, sort: str = "priority", order: str | None = None,
) -> Response:
    filters = _worklist_filters(tier, department, stage, coordinator_id, review, plan_status, overdue_only, q, sort, order)
    return Response(worklist.export_csv(conn, user, filters), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="worklist.csv"'})


# ---- 6. plans and interventions --------------------------------------------------------------------------------

@router.get("/interventions/catalog", tags=["plans"])
def intervention_catalog() -> list[dict[str, Any]]:
    return [dict(item) for item in catalog.INTERVENTION_CATALOG]


@router.get("/interventions", tags=["plans"])
def list_interventions(
    conn: Conn, paging: Paging, encounter_id: int | None = None, status: str | None = None, type: str | None = None,
    owner_role: str | None = None, assigned_to: int | None = None,
) -> dict[str, Any]:
    return plans.list_interventions(conn, encounter_id=encounter_id, statuses=multi(status), types=multi(type),
                                    owner_role=owner_role, assigned_to=assigned_to, page=paging.page,
                                    page_size=paging.page_size)


@router.patch("/interventions/{intervention_id}", tags=["plans"])
def update_intervention(conn: Conn, user: User, intervention_id: int, body: schemas.InterventionUpdate) -> dict[str, Any]:
    return plans.update_intervention(conn, user, intervention_id, body.given())


@router.delete("/interventions/{intervention_id}", status_code=204, tags=["plans"])
def delete_intervention(conn: Conn, user: User, intervention_id: int) -> Response:
    plans.delete_intervention(conn, user, intervention_id)
    return Response(status_code=204)


@router.get("/encounters/{encounter_id}/plans", tags=["plans"])
def encounter_plans(conn: Conn, encounter_id: int) -> list[dict[str, Any]]:
    return plans.for_encounter(conn, encounter_id)


@router.post("/encounters/{encounter_id}/plans/regenerate", status_code=201, tags=["plans"])
def regenerate_plan(conn: Conn, user: User, encounter_id: int) -> dict[str, Any]:
    records.require_active(records.get_encounter_row(conn, encounter_id), "draft a new plan")
    return plans.get(conn, plans.generate_rules_plan(conn, user, encounter_id))


@router.get("/plans/{plan_id}", tags=["plans"])
def get_plan(conn: Conn, plan_id: int) -> dict[str, Any]:
    return plans.get(conn, plan_id)


@router.post("/plans/{plan_id}/interventions", status_code=201, tags=["plans"])
def add_intervention(conn: Conn, user: User, plan_id: int, body: schemas.InterventionCreate) -> dict[str, Any]:
    return plans.add_intervention(conn, user, plan_id, body.given())


# ---- 7. reviews ---------------------------------------------------------------------------------------------------

@router.get("/reviews/queue", tags=["reviews"])
def review_queue(
    conn: Conn, user: User, paging: Paging, status: str = "pending", tier: str | None = None,
    department: str | None = None, target_type: str | None = None, q: str | None = None, sort: str = "priority",
) -> dict[str, Any]:
    return reviews.queue(conn, user, status=status, tiers=multi(tier), departments=multi(department),
                         target_types=multi(target_type), q=q, sort=sort, page=paging.page, page_size=paging.page_size)


@router.get("/reviews/stats", tags=["reviews"])
def review_stats(conn: Conn) -> dict[str, Any]:
    return reviews.stats(conn)


@router.get("/reviews", tags=["reviews"])
def list_reviews(
    conn: Conn, paging: Paging, encounter_id: int | None = None, reviewer_id: int | None = None,
    target_type: str | None = None, decision: str | None = None,
) -> dict[str, Any]:
    return reviews.list_reviews(conn, encounter_id=encounter_id, reviewer_id=reviewer_id, target_type=target_type,
                                decision=decision, page=paging.page, page_size=paging.page_size)


@router.post("/reviews", status_code=201, tags=["reviews"])
def submit_review(conn: Conn, user: User, body: schemas.ReviewDecisionRequest) -> dict[str, Any]:
    return reviews.decide(conn, user, body.given())


# ---- 8. follow-up tasks ----------------------------------------------------------------------------------------------

@router.get("/followups", tags=["followups"])
def list_followups(
    conn: Conn, user: User, paging: Paging, status: str | None = None, overdue: bool = False, due: str | None = None,
    assigned_to: str | None = None, owner_role: str | None = None, encounter_id: int | None = None,
    type: str | None = None, tier: str | None = None, department: str | None = None, due_from: str | None = None,
    due_to: str | None = None, q: str | None = None, sort: str = "due_at", order: str | None = None,
) -> dict[str, Any]:
    return followups.list_tasks(
        conn, user, statuses=multi(status), overdue=overdue, due=due, assigned_to=assigned_to, owner_role=owner_role,
        encounter_id=encounter_id, types=multi(type), tiers=multi(tier), departments=multi(department),
        due_from=due_from, due_to=due_to, q=q, sort=sort, order=order, page=paging.page, page_size=paging.page_size)


@router.get("/followups/summary", tags=["followups"])
def followup_summary(conn: Conn, user: User, assigned_to: str | None = None) -> dict[str, Any]:
    return followups.summary(conn, user, assigned_to)


@router.post("/followups", status_code=201, tags=["followups"])
def create_followup(conn: Conn, user: User, body: schemas.FollowupCreate) -> dict[str, Any]:
    return followups.create_from_request(conn, user, body.given())


@router.get("/followups/{task_id}", tags=["followups"])
def get_followup(conn: Conn, task_id: int) -> dict[str, Any]:
    return followups.get(conn, task_id)


@router.patch("/followups/{task_id}", tags=["followups"])
def update_followup(conn: Conn, user: User, task_id: int, body: schemas.FollowupUpdate) -> dict[str, Any]:
    return followups.update(conn, user, task_id, body.given())


# ---- 9. reminders -----------------------------------------------------------------------------------------------------

@router.get("/reminders", tags=["reminders"])
def list_reminders(
    conn: Conn, paging: Paging, encounter_id: int | None = None, status: str | None = None, channel: str | None = None,
    purpose: str | None = None, language: str | None = None, auto_generated: bool | None = None, q: str | None = None,
) -> dict[str, Any]:
    return reminders.list_reminders(conn, encounter_id=encounter_id, statuses=multi(status), channels=multi(channel),
                                    purpose=purpose, language=language, auto_generated=auto_generated, q=q,
                                    page=paging.page, page_size=paging.page_size)


@router.get("/reminders/stats", tags=["reminders"])
def reminder_stats(conn: Conn) -> dict[str, Any]:
    return reminders.stats(conn)


@router.post("/reminders/generate", status_code=201, tags=["reminders"])
def generate_reminder(conn: Conn, user: User, body: schemas.ReminderGenerateRequest) -> dict[str, Any]:
    return reminders.get(conn, reminders.generate(conn, user, body.given()))


@router.post("/reminders/run-due", tags=["reminders"])
def run_due_reminders(conn: Conn, user: User, body: schemas.RunDueRequest | None = None) -> dict[str, Any]:
    return reminders.run_due(conn, user, (body.within_hours if body and body.within_hours else 48))


@router.get("/reminders/{reminder_id}", tags=["reminders"])
def get_reminder(conn: Conn, reminder_id: int) -> dict[str, Any]:
    return reminders.get(conn, reminder_id)


@router.patch("/reminders/{reminder_id}", tags=["reminders"])
def update_reminder(conn: Conn, user: User, reminder_id: int, body: schemas.ReminderUpdate) -> dict[str, Any]:
    return reminders.patch(conn, user, reminder_id, body.given())


@router.post("/reminders/{reminder_id}/send", tags=["reminders"])
def send_reminder(conn: Conn, user: User, reminder_id: int) -> dict[str, Any]:
    return reminders.send(conn, user, reminder_id)


# ---- 10. discharge summaries ---------------------------------------------------------------------------------------------

@router.get("/encounters/{encounter_id}/discharge-summary", tags=["discharge-summaries"])
def encounter_summaries(conn: Conn, encounter_id: int, language: str | None = None,
                        include_history: bool = False) -> list[dict[str, Any]]:
    records.get_encounter_row(conn, encounter_id)
    return summaries.for_encounter(conn, encounter_id, language, include_history)


@router.post("/encounters/{encounter_id}/discharge-summary", status_code=201, tags=["discharge-summaries"])
def generate_summary(conn: Conn, user: User, encounter_id: int,
                     body: schemas.DischargeSummaryGenerateRequest | None = None) -> dict[str, Any]:
    return summaries.generate(conn, user, encounter_id, body.language if body else None,
                              body.reading_level if body else None)


@router.get("/discharge-summaries/{summary_id}", tags=["discharge-summaries"])
def get_summary(conn: Conn, summary_id: int) -> dict[str, Any]:
    return summaries.get(conn, summary_id)


@router.patch("/discharge-summaries/{summary_id}", tags=["discharge-summaries"])
def update_summary(conn: Conn, user: User, summary_id: int, body: schemas.DischargeSummaryUpdate) -> dict[str, Any]:
    return summaries.patch(conn, user, summary_id, body.given())


@router.get("/discharge-summaries/{summary_id}/text", tags=["discharge-summaries"])
def summary_text(conn: Conn, summary_id: int) -> Response:
    filename, text = summaries.printable_text(conn, summary_id)
    return Response(text, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
