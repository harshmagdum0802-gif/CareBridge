"""API contract sections 11 to 15: agent pipeline (with SSE), knowledge base, chat, dashboard,
capacity, audit."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from app.api import schemas
from app.api.deps import Conn, Paging, User, multi
from app.services import agent_runs, ai_adapter, analytics, audit, capacity, chat
from app.services.errors import BadRequest, ValidationFailed

router = APIRouter()


# ---- 11. agents ----------------------------------------------------------------------------------------------

@router.get("/agents", tags=["agents"])
def agent_roster() -> list[dict[str, Any]]:
    return ai_adapter.agent_roster()


@router.get("/agents/runs", tags=["agents"])
def list_runs(conn: Conn, paging: Paging, encounter_id: int | None = None, status: str | None = None) -> dict[str, Any]:
    return agent_runs.list_runs(conn, encounter_id=encounter_id, status=status, page=paging.page,
                                page_size=paging.page_size)


@router.post("/agents/runs", status_code=202, tags=["agents"])
def start_run(conn: Conn, user: User, body: schemas.AgentRunRequest) -> dict[str, Any]:
    return agent_runs.start_run(conn, user, body.encounter_id, body.language, bool(body.force_offline))


@router.get("/agents/runs/{run_id}", tags=["agents"])
def get_run(conn: Conn, run_id: int) -> dict[str, Any]:
    return agent_runs.get(conn, run_id)


@router.get("/agents/runs/{run_id}/stream", tags=["agents"])
def stream_run(conn: Conn, run_id: int) -> StreamingResponse:
    agent_runs.get_summary(conn, run_id)              # 404 before the stream starts
    return StreamingResponse(
        agent_runs.stream(run_id), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# ---- 12. knowledge base and chat --------------------------------------------------------------------------------

@router.get("/kb/documents", tags=["knowledge"])
def kb_documents(category: str | None = None) -> list[dict[str, Any]]:
    return ai_adapter.kb_documents(category or None)


@router.get("/kb/documents/{doc_id}", tags=["knowledge"])
def kb_document(doc_id: str) -> dict[str, Any]:
    return ai_adapter.kb_document(doc_id)


@router.get("/kb/search", tags=["knowledge"])
def kb_search(q: Annotated[str, Query(max_length=500)], k: int = 5, category: str | None = None) -> dict[str, Any]:
    if not q.strip():
        raise BadRequest("q must not be empty")
    return ai_adapter.kb_search(q.strip(), k=max(1, min(20, k)), category=category or None)


@router.post("/chat", tags=["chat"])
def post_chat(conn: Conn, user: User, body: schemas.ChatRequest) -> dict[str, Any]:
    return chat.send(conn, user, body.message, body.session_id, body.encounter_id)


@router.get("/chat/suggestions", tags=["chat"])
def chat_suggestions(conn: Conn, encounter_id: int | None = None) -> list[str]:
    return chat.suggestions(conn, encounter_id)


@router.get("/chat/sessions/{session_id}", tags=["chat"])
def chat_session(conn: Conn, session_id: str) -> dict[str, Any]:
    return chat.get_session(conn, session_id)


# ---- 13. dashboard ---------------------------------------------------------------------------------------------------

@router.get("/dashboard/kpis", tags=["dashboard"])
def dashboard_kpis(conn: Conn, department: str | None = None) -> dict[str, Any]:
    return analytics.kpis(conn, multi(department))


@router.get("/dashboard/readmission-trends", tags=["dashboard"])
def dashboard_trends(conn: Conn, months: int = 12, department: str | None = None) -> dict[str, Any]:
    return analytics.readmission_trends(conn, months, multi(department))


@router.get("/dashboard/departments", tags=["dashboard"])
def dashboard_departments(conn: Conn) -> list[dict[str, Any]]:
    return analytics.departments(conn)


@router.get("/dashboard/risk-distribution", tags=["dashboard"])
def dashboard_risk_distribution(conn: Conn, cohort: str = "active", department: str | None = None) -> dict[str, Any]:
    return analytics.risk_distribution(conn, cohort, multi(department))


@router.get("/dashboard/top-drivers", tags=["dashboard"])
def dashboard_top_drivers(conn: Conn, tier: str | None = None, department: str | None = None, limit: int = 10,
                          cohort: str = "active") -> list[dict[str, Any]]:
    return analytics.top_drivers(conn, multi(tier), multi(department), limit, cohort)


@router.get("/dashboard/intervention-effectiveness", tags=["dashboard"])
def dashboard_effectiveness(conn: Conn, department: str | None = None) -> dict[str, Any]:
    return analytics.intervention_effectiveness(conn, multi(department))


@router.get("/dashboard/coordinator-workload", tags=["dashboard"])
def dashboard_workload(conn: Conn) -> list[dict[str, Any]]:
    return analytics.coordinator_workload(conn)


# ---- 14. capacity -----------------------------------------------------------------------------------------------------

@router.get("/capacity/estimate", tags=["capacity"])
def capacity_estimate(conn: Conn, department: str | None = None) -> dict[str, Any]:
    try:
        return capacity.simulate(conn, {"department": department})
    except ValidationFailed as exc:
        raise BadRequest("department is not a known department") from exc


@router.post("/capacity/simulate", tags=["capacity"])
def capacity_simulate(conn: Conn, body: schemas.CapacityParams | None = None) -> dict[str, Any]:
    return capacity.simulate(conn, body.given() if body else {})


# ---- 15. audit ---------------------------------------------------------------------------------------------------------

@router.get("/audit", tags=["audit"])
def audit_log(
    conn: Conn, paging: Paging, encounter_id: int | None = None, patient_id: int | None = None,
    actor_id: int | None = None, action: str | None = None, entity_type: str | None = None,
    from_: Annotated[str | None, Query(alias="from")] = None, to: str | None = None, q: str | None = None,
) -> dict[str, Any]:
    try:
        return audit.list_entries(conn, encounter_id=encounter_id, patient_id=patient_id, actor_id=actor_id,
                                  actions=multi(action), entity_type=entity_type, from_=from_, to=to, q=q,
                                  page=paging.page, page_size=paging.page_size)
    except ValueError as exc:
        raise BadRequest("from and to must be ISO-8601 datetimes") from exc


@router.get("/audit/actions", tags=["audit"])
def audit_actions(conn: Conn) -> list[str]:
    return audit.distinct_actions(conn)
