"""Risk scoring: persist model predictions as risk assessments, serve them, run what-if scenarios."""
from __future__ import annotations

import sqlite3
from typing import Any, Mapping

from app.config import settings
from app.services import audit, ml_adapter, records, users, util
from app.services.errors import BadRequest, NotFound

TIER_LABELS = {"low": "Low", "moderate": "Moderate", "high": "High", "critical": "Critical"}


def review_required(tier: str | None) -> bool:
    return tier in settings.review_required_tiers


def effective_tier_of(row: Mapping[str, Any]) -> str:
    if row["review_status"] in ("overridden", "dismissed") and row["override_tier"]:
        return row["override_tier"]
    return row["tier"]


# ---- persistence -----------------------------------------------------------------------------

def persist_assessment(
    conn: sqlite3.Connection, encounter_id: int, prediction: Mapping[str, Any], features: Mapping[str, Any],
    trigger: str, actor: Mapping[str, Any] | None = None, *, write_audit: bool = True,
    created_at: str | None = None,
) -> int:
    """Store a prediction as the new current assessment of the encounter (state machine 7.1)."""
    stamp = created_at or util.now_iso()
    tier = prediction["tier"]
    status = "pending" if review_required(tier) else "not_required"
    conn.execute("UPDATE risk_assessments SET is_current = 0 WHERE encounter_id = ? AND is_current = 1", (encounter_id,))
    cursor = conn.execute(
        "INSERT INTO risk_assessments (encounter_id, probability, risk_score, percentile, tier, baseline_probability,"
        " model_version, features_json, is_current, trigger, review_status, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,1,?,?,?)",
        (encounter_id, float(prediction["probability"]), int(prediction["risk_score"]), float(prediction["percentile"]),
         tier, float(prediction["baseline_probability"]), prediction["model_version"], util.dumps(features),
         trigger, status, stamp),
    )
    assessment_id = int(cursor.lastrowid or 0)
    conn.executemany(
        "INSERT INTO risk_drivers (assessment_id, rank, feature, label, value, contribution, contribution_pct,"
        " direction, category, modifiable, explanation) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [
            (assessment_id, int(driver["rank"]), driver["feature"], driver["label"], str(driver["value"]),
             float(driver["contribution"]), float(driver["contribution_pct"]), driver["direction"],
             driver["category"], int(bool(driver["modifiable"])), driver["explanation"])
            for driver in prediction.get("drivers", [])
        ],
    )
    conn.execute(
        "UPDATE encounters SET current_assessment_id = ?, risk_probability = ?, risk_score = ?, risk_percentile = ?,"
        " risk_tier = ?, effective_tier = ?, risk_review_status = ?, updated_at = ? WHERE id = ?",
        (assessment_id, float(prediction["probability"]), int(prediction["risk_score"]),
         float(prediction["percentile"]), tier, tier, status, stamp, encounter_id),
    )
    if review_required(tier):
        escalate_draft_plan(conn, encounter_id)
    if write_audit:
        patient_id = conn.execute("SELECT patient_id FROM encounters WHERE id = ?", (encounter_id,)).fetchone()[0]
        audit.log(
            conn, actor, "risk.scored", "risk_assessment", assessment_id,
            f"Risk scored {int(prediction['risk_score'])}% ({TIER_LABELS.get(tier, tier)} tier, "
            f"{float(prediction['percentile']):.0f}th percentile)"
            + ("; clinician review required" if status == "pending" else ""),
            encounter_id=encounter_id, patient_id=patient_id,
            details={"trigger": trigger, "probability": prediction["probability"], "tier": tier,
                     "model_version": prediction["model_version"], "review_status": status},
        )
    return assessment_id


def escalate_draft_plan(conn: sqlite3.Connection, encounter_id: int) -> None:
    """Mandatory review rule: an unreviewed plan of a high or critical patient must wait for a clinician."""
    conn.execute(
        "UPDATE intervention_plans SET status = 'pending_review' WHERE encounter_id = ? AND is_current = 1"
        " AND status = 'draft'",
        (encounter_id,),
    )


def score_encounter(
    conn: sqlite3.Connection, encounter_id: int, trigger: str, actor: Mapping[str, Any] | None = None,
) -> int:
    encounter = records.get_encounter_row(conn, encounter_id)
    features = records.features_of(encounter)
    prediction = ml_adapter.predict(features, top_k=settings.top_k_drivers)
    return persist_assessment(conn, encounter_id, prediction, features, trigger, actor)


# ---- reads -----------------------------------------------------------------------------------

def _driver_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "rank": row["rank"], "feature": row["feature"], "label": row["label"], "value": row["value"],
        "contribution": row["contribution"], "contribution_pct": row["contribution_pct"],
        "direction": row["direction"], "category": row["category"], "modifiable": bool(row["modifiable"]),
        "explanation": row["explanation"],
    }


def drivers_for(conn: sqlite3.Connection, assessment_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    result: dict[int, list[dict[str, Any]]] = {assessment_id: [] for assessment_id in assessment_ids}
    if not assessment_ids:
        return result
    rows = conn.execute(
        f"SELECT * FROM risk_drivers WHERE assessment_id IN ({','.join('?' for _ in assessment_ids)})"
        " ORDER BY assessment_id, rank",
        assessment_ids,
    ).fetchall()
    for row in rows:
        result[row["assessment_id"]].append(_driver_dict(row))
    return result


def assessment_dict(conn: sqlite3.Connection, row: Mapping[str, Any], drivers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if drivers is None:
        drivers = drivers_for(conn, [row["id"]])[row["id"]]
    return {
        "id": row["id"], "encounter_id": row["encounter_id"], "probability": row["probability"],
        "risk_score": row["risk_score"], "percentile": row["percentile"], "tier": row["tier"],
        "baseline_probability": row["baseline_probability"], "model_version": row["model_version"],
        "drivers": drivers, "effective_tier": effective_tier_of(row),
        "review_required": review_required(row["tier"]) or review_required(effective_tier_of(row)),
        "review_status": row["review_status"], "override_tier": row["override_tier"],
        "reviewed_by": users.ref(conn, row["reviewed_by"]), "reviewed_at": row["reviewed_at"],
        "review_notes": row["review_notes"], "trigger": row["trigger"], "is_current": bool(row["is_current"]),
        "created_at": row["created_at"],
    }


def current_row(conn: sqlite3.Connection, encounter_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM risk_assessments WHERE encounter_id = ? AND is_current = 1 ORDER BY id DESC LIMIT 1",
        (encounter_id,),
    ).fetchone()


def current(conn: sqlite3.Connection, encounter_id: int) -> dict[str, Any] | None:
    row = current_row(conn, encounter_id)
    return assessment_dict(conn, row) if row is not None else None


def require_current(conn: sqlite3.Connection, encounter_id: int) -> dict[str, Any]:
    records.get_encounter_row(conn, encounter_id)
    assessment = current(conn, encounter_id)
    if assessment is None:
        raise NotFound(f"Encounter {encounter_id} has no risk assessment yet")
    return assessment


def history(conn: sqlite3.Connection, encounter_id: int) -> list[dict[str, Any]]:
    records.get_encounter_row(conn, encounter_id)
    rows = conn.execute(
        "SELECT * FROM risk_assessments WHERE encounter_id = ? ORDER BY id DESC", (encounter_id,)
    ).fetchall()
    drivers = drivers_for(conn, [row["id"] for row in rows])
    return [assessment_dict(conn, row, drivers[row["id"]]) for row in rows]


def get_row(conn: sqlite3.Connection, assessment_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM risk_assessments WHERE id = ?", (assessment_id,)).fetchone()
    if row is None:
        raise NotFound(f"Risk assessment {assessment_id} not found")
    return row


# ---- ad-hoc scoring ----------------------------------------------------------------------------

def what_if(
    conn: sqlite3.Connection, encounter_id: int | None, features: Mapping[str, Any] | None,
    overrides: Mapping[str, Any],
) -> dict[str, Any]:
    if encounter_id is not None:
        baseline = records.features_of(records.get_encounter_row(conn, encounter_id))
        if features:
            baseline = {**baseline, **features}
    elif features is not None:
        baseline = dict(features)
    else:
        raise BadRequest("Provide encounter_id or features as the what-if baseline")
    return ml_adapter.what_if(baseline, dict(overrides), top_k=settings.top_k_drivers)


def score_adhoc(features: Mapping[str, Any]) -> dict[str, Any]:
    return ml_adapter.predict(dict(features), top_k=settings.top_k_drivers)
