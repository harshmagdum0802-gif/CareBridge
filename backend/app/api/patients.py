"""API contract sections 3 and 4: patients, encounters, ingestion, risk, model card."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import Response

from app.api import schemas
from app.api.deps import Conn, Paging, User, multi
from app.services import audit, encounters, ingestion, ml_adapter, records, scoring
from app.services.errors import BadRequest

router = APIRouter(tags=["patients"])
MAX_UPLOAD_BYTES = 8 * 1024 * 1024


# ---- patients ---------------------------------------------------------------------------------------------

@router.get("/patients")
def list_patients(
    conn: Conn, paging: Paging, q: str | None = None, cohort: str = "active", status: str | None = None,
    tier: str | None = None, department: str | None = None, coordinator_id: str | None = None,
    outcome: str | None = None, sort: str = "risk", order: str | None = None,
) -> dict[str, Any]:
    return encounters.list_patients(
        conn, q=q, cohort=cohort, status=status, tiers=multi(tier), departments=multi(department),
        coordinator_id=coordinator_id, outcome=outcome, sort=sort, order=order, page=paging.page,
        page_size=paging.page_size)


@router.post("/patients", status_code=201)
def create_patient(conn: Conn, user: User, body: schemas.PatientCreate) -> dict[str, Any]:
    encounter_id = ingestion.create_patient(conn, user, body.given())
    return encounters.detail(conn, encounter_id)


# Fixed paths are registered before /patients/{patient_id}.
@router.get("/patients/upload/template")
def upload_template() -> Response:
    return Response(ingestion.csv_template(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="patient_upload_template.csv"'})


@router.post("/patients/upload")
def upload_patients(
    conn: Conn, user: User, file: Annotated[UploadFile, File()], status: Annotated[str, Form()] = "inpatient",
) -> dict[str, Any]:
    payload = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(payload) > MAX_UPLOAD_BYTES:
        raise BadRequest("The file is larger than 8 MB")
    if not payload.strip():
        raise BadRequest("The uploaded file is empty")
    return ingestion.upload_csv(conn, user, file.filename or "upload.csv", payload, status)


@router.get("/patients/{patient_id}")
def get_patient(conn: Conn, patient_id: int) -> dict[str, Any]:
    return encounters.patient_detail(conn, patient_id)


# ---- encounters ---------------------------------------------------------------------------------------------

@router.get("/encounters/{encounter_id}")
def get_encounter(conn: Conn, encounter_id: int) -> dict[str, Any]:
    return encounters.detail(conn, encounter_id)


@router.patch("/encounters/{encounter_id}")
def update_encounter(conn: Conn, user: User, encounter_id: int, body: schemas.EncounterUpdate) -> dict[str, Any]:
    return encounters.update(conn, user, encounter_id, body.given())


@router.post("/encounters/{encounter_id}/rescore")
def rescore_encounter(conn: Conn, user: User, encounter_id: int) -> dict[str, Any]:
    return encounters.rescore(conn, user, encounter_id)


@router.post("/encounters/{encounter_id}/discharge")
def discharge_encounter(conn: Conn, user: User, encounter_id: int,
                        body: schemas.DischargeRequest | None = None) -> dict[str, Any]:
    return encounters.discharge(conn, user, encounter_id, body.given() if body else {})


@router.post("/encounters/{encounter_id}/outcome")
def record_outcome(conn: Conn, user: User, encounter_id: int, body: schemas.OutcomeRequest) -> dict[str, Any]:
    return encounters.record_outcome(conn, user, encounter_id, body.given())


@router.get("/encounters/{encounter_id}/timeline")
def encounter_timeline(conn: Conn, encounter_id: int) -> list[dict[str, Any]]:
    records.get_encounter_row(conn, encounter_id)
    return audit.timeline(conn, encounter_id)


# ---- risk -----------------------------------------------------------------------------------------------------

@router.get("/encounters/{encounter_id}/risk")
def current_risk(conn: Conn, encounter_id: int) -> dict[str, Any]:
    return scoring.require_current(conn, encounter_id)


@router.get("/encounters/{encounter_id}/risk/history")
def risk_history(conn: Conn, encounter_id: int) -> list[dict[str, Any]]:
    return scoring.history(conn, encounter_id)


@router.post("/risk/what-if")
def what_if(conn: Conn, body: schemas.WhatIfRequest) -> dict[str, Any]:
    ingestion.validate_partial_features(body.overrides, prefix="overrides.")
    if body.features:
        ingestion.validate_partial_features(body.features)
    return scoring.what_if(conn, body.encounter_id, body.features, body.overrides)


@router.post("/risk/score")
def score(body: schemas.ScoreRequest) -> dict[str, Any]:
    ingestion.validate_partial_features(body.features)
    return scoring.score_adhoc(body.features)


@router.get("/model/card")
def model_card() -> dict[str, Any]:
    return ml_adapter.model_card()
