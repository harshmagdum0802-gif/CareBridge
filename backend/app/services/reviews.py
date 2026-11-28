"""Clinician-in-the-loop review (ARCHITECTURE section 7).

This module is the only code path that can confirm a risk flag, activate a plan or approve a
discharge summary. The mandatory-review rule is enforced here, on the server: targets on high
or critical encounters, every risk flag and every discharge summary need the `clinician` role.
"""
from __future__ import annotations

import sqlite3
import statistics
from datetime import timedelta
from typing import Any, Mapping

from app.contracts import LANGUAGES, RISK_TIERS
from app.services import audit, plans, records, scoring, summaries, users, util, worklist
from app.services.errors import BadRequest, Conflict, Forbidden, ValidationFailed

TARGET_TYPES = ("risk_flag", "plan", "discharge_summary")
DECISIONS = ("approve", "modify", "reject")
DECISION_WORDS = {"approve": "approved", "modify": "modified", "reject": "rejected"}


# ---- permissions ---------------------------------------------------------------------------------------

def may_review(actor: Mapping[str, Any], target_type: str, effective_tier: str | None) -> bool:
    if actor.get("role") == "clinician":
        return True
    if target_type == "plan" and actor.get("role") == "coordinator":
        return not scoring.review_required(effective_tier)
    return False


def _require_reviewer(actor: Mapping[str, Any], target_type: str, effective_tier: str | None) -> None:
    if may_review(actor, target_type, effective_tier):
        return
    what = {"risk_flag": "risk flags", "plan": f"plans for {effective_tier}-risk patients",
            "discharge_summary": "discharge summaries"}[target_type]
    raise Forbidden(f"Clinician review required: a {actor.get('role')} may not review {what}")


# ---- pending targets -------------------------------------------------------------------------------------

def pending_refs(conn: sqlite3.Connection, encounter_id: int) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    assessment = conn.execute(
        "SELECT id, tier, created_at FROM risk_assessments WHERE encounter_id = ? AND is_current = 1"
        " AND review_status = 'pending'", (encounter_id,)).fetchone()
    if assessment is not None:
        refs.append({"target_type": "risk_flag", "target_id": assessment["id"],
                     "label": f"{scoring.TIER_LABELS.get(assessment['tier'], assessment['tier'])} risk flag",
                     "created_at": assessment["created_at"]})
    plan = conn.execute(
        "SELECT id, version, source, created_at FROM intervention_plans WHERE encounter_id = ? AND is_current = 1"
        " AND status = 'pending_review'", (encounter_id,)).fetchone()
    if plan is not None:
        origin = {"rules": "rule engine", "agents": "AI care team", "manual": "manual"}.get(plan["source"], plan["source"])
        refs.append({"target_type": "plan", "target_id": plan["id"],
                     "label": f"Intervention plan v{plan['version']} ({origin})", "created_at": plan["created_at"]})
    for summary in conn.execute(
        "SELECT id, language, version, created_at FROM discharge_summaries WHERE encounter_id = ? AND is_current = 1"
        " AND status = 'draft' ORDER BY language", (encounter_id,)):
        refs.append({"target_type": "discharge_summary", "target_id": summary["id"],
                     "label": f"Discharge summary ({LANGUAGES.get(summary['language'], summary['language'])}) v{summary['version']}",
                     "created_at": summary["created_at"]})
    return refs


# ---- decisions --------------------------------------------------------------------------------------------

def decide(conn: sqlite3.Connection, actor: Mapping[str, Any], request: Mapping[str, Any]) -> dict[str, Any]:
    target_type, decision = request["target_type"], request["decision"]
    target_id = int(request["target_id"])
    notes = (request.get("notes") or "").strip() or None
    modifications: dict[str, Any] = dict(request.get("modifications") or {})
    if target_type not in TARGET_TYPES:
        raise ValidationFailed({"target_type": f"must be one of {', '.join(TARGET_TYPES)}"})
    if decision not in DECISIONS:
        raise ValidationFailed({"decision": f"must be one of {', '.join(DECISIONS)}"})
    if decision == "reject" and not notes:
        raise ValidationFailed({"notes": "a reason is required when rejecting"})

    handler = {"risk_flag": _decide_risk_flag, "plan": _decide_plan, "discharge_summary": _decide_summary}[target_type]
    outcome = handler(conn, actor, target_id, decision, notes, modifications)

    encounter = records.get_encounter_row(conn, outcome["encounter_id"])
    stamp = util.now_iso()
    cursor = conn.execute(
        "INSERT INTO reviews (encounter_id, target_type, target_id, decision, notes, modifications_json, reviewer_id,"
        " reviewer_name, reviewer_role, tier_at_review, target_created_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (encounter["id"], target_type, target_id, decision, notes,
         util.dumps(modifications) if modifications else None, actor["id"], actor["name"], actor["role"],
         outcome["tier_at_review"], outcome["target_created_at"], stamp),
    )
    review_id = int(cursor.lastrowid or 0)
    audit.log(
        conn, actor, outcome["audit_action"], outcome["entity_type"], target_id, outcome["summary"],
        encounter_id=encounter["id"], patient_id=encounter["patient_id"],
        details={"decision": decision, "before": {"status": outcome["before_status"]},
                 "after": {"status": outcome["new_status"]}, "notes": notes, "review_id": review_id,
                 **outcome.get("details", {})},
    )
    return {
        "review": get_review(conn, review_id), "encounter_id": encounter["id"], "new_status": outcome["new_status"],
        "effective_tier": encounter["effective_tier"], "created_task_ids": outcome.get("created_task_ids", []),
        "cancelled_task_ids": outcome.get("cancelled_task_ids", []),
        "remaining_pending": pending_refs(conn, encounter["id"]),
    }


def _decide_risk_flag(conn: sqlite3.Connection, actor: Mapping[str, Any], assessment_id: int, decision: str,
                      notes: str | None, modifications: Mapping[str, Any]) -> dict[str, Any]:
    assessment = scoring.get_row(conn, assessment_id)
    if not assessment["is_current"]:
        raise Conflict("This risk assessment has been replaced by a newer score; review the current one")
    before_tier = scoring.effective_tier_of(assessment)
    _require_reviewer(actor, "risk_flag", before_tier)
    before_status = assessment["review_status"]
    override = modifications.get("override_tier")
    if override is not None and override not in RISK_TIERS:
        raise ValidationFailed({"modifications.override_tier": f"must be one of {', '.join(RISK_TIERS)}"})
    if decision == "approve":
        if before_status == "not_required":
            raise Conflict("This risk flag does not require review. Use 'modify' with an override tier to escalate it.")
        new_status, override_tier = "confirmed", None
    elif decision == "modify":
        if not override:
            raise ValidationFailed({"modifications.override_tier": "is required to override a risk flag"})
        new_status, override_tier = "overridden", override
    else:
        if before_status == "not_required":
            raise Conflict("This risk flag does not require review and cannot be dismissed")
        new_status, override_tier = "dismissed", override or "moderate"
    effective = override_tier or assessment["tier"]
    stamp = util.now_iso()
    conn.execute(
        "UPDATE risk_assessments SET review_status = ?, override_tier = ?, reviewed_by = ?, reviewed_at = ?,"
        " review_notes = ? WHERE id = ?",
        (new_status, override_tier, actor["id"], stamp, notes, assessment_id),
    )
    conn.execute("UPDATE encounters SET effective_tier = ?, risk_review_status = ?, updated_at = ? WHERE id = ?",
                 (effective, new_status, stamp, assessment["encounter_id"]))
    if scoring.review_required(effective):
        scoring.escalate_draft_plan(conn, assessment["encounter_id"])
    label = scoring.TIER_LABELS.get(assessment["tier"], assessment["tier"])
    text = {
        "confirmed": f"{label} risk flag confirmed",
        "overridden": f"Risk tier overridden: {assessment['tier']} -> {effective}",
        "dismissed": f"{label} risk flag dismissed; managed as {effective}",
    }[new_status]
    return {
        "encounter_id": assessment["encounter_id"], "new_status": new_status, "before_status": before_status,
        "tier_at_review": before_tier, "target_created_at": assessment["created_at"], "audit_action": "risk.reviewed",
        "entity_type": "risk_assessment", "summary": text,
        "details": {"model_tier": assessment["tier"], "effective_tier": effective, "override_tier": override_tier},
    }


def _decide_plan(conn: sqlite3.Connection, actor: Mapping[str, Any], plan_id: int, decision: str,
                 notes: str | None, modifications: Mapping[str, Any]) -> dict[str, Any]:
    plan = plans.get_row(conn, plan_id)
    encounter = records.get_encounter_row(conn, plan["encounter_id"])
    tier = encounter["effective_tier"]
    _require_reviewer(actor, "plan", tier)
    if plan["status"] not in plans.UNREVIEWED_STATUSES:
        raise Conflict(f"Plan v{plan['version']} is {plan['status']} and can no longer be reviewed")
    result: dict[str, Any] = {
        "encounter_id": encounter["id"], "before_status": plan["status"], "tier_at_review": tier,
        "target_created_at": plan["created_at"], "audit_action": "plan.reviewed", "entity_type": "plan",
    }
    if decision == "reject":
        plans.reject(conn, actor, plan, notes or "")
        result.update(new_status="rejected", summary=f"Plan v{plan['version']} rejected")
        return result
    change_text = ""
    if decision == "modify":
        edits = modifications.get("interventions")
        if not isinstance(edits, list) or not edits:
            raise ValidationFailed({"modifications.interventions": "the full final list of interventions is required"})
        kept, added, removed = plans.apply_modifications(conn, actor, plan, edits, modifications.get("summary"))
        change_text = f": {removed} intervention{'s' if removed != 1 else ''} removed, {added} added, {kept} kept"
        result["details"] = {"kept": kept, "added": added, "removed": removed}
    new_status = "approved" if decision == "approve" else "modified"
    created, cancelled = plans.activate(conn, actor, plan, new_status, notes)
    result.update(
        new_status=new_status, created_task_ids=created, cancelled_task_ids=cancelled,
        summary=f"Plan v{plan['version']} {new_status}{change_text}; {len(created)} follow-up task"
                f"{'s' if len(created) != 1 else ''} created",
    )
    return result


def _decide_summary(conn: sqlite3.Connection, actor: Mapping[str, Any], summary_id: int, decision: str,
                    notes: str | None, modifications: Mapping[str, Any]) -> dict[str, Any]:
    row = summaries.get_row(conn, summary_id)
    encounter = records.get_encounter_row(conn, row["encounter_id"])
    _require_reviewer(actor, "discharge_summary", encounter["effective_tier"])
    if row["status"] != "draft":
        raise Conflict(f"This discharge summary is {row['status']} and can no longer be reviewed")
    language = LANGUAGES.get(row["language"], row["language"])
    if decision == "reject":
        summaries.set_review(conn, actor, summary_id, "rejected", notes)
        new_status, text = "rejected", f"Discharge summary ({language}) rejected"
    else:
        edited = decision == "modify" and any(
            modifications.get(key) is not None for key in ("title", "greeting", "sections", "medications"))
        if edited:
            summaries.edit(conn, actor, summary_id, modifications, prefix="modifications.", write_audit=False)
        summaries.set_review(conn, actor, summary_id, "approved", notes)
        new_status = "approved"
        text = f"Discharge summary ({language}) approved" + (" with edits" if edited else "") + "; it may now be released to the patient"
    return {
        "encounter_id": encounter["id"], "new_status": new_status, "before_status": "draft",
        "tier_at_review": encounter["effective_tier"] or "low", "target_created_at": row["created_at"],
        "audit_action": "summary.reviewed", "entity_type": "discharge_summary", "summary": text,
        "details": {"language": row["language"]},
    }


# ---- history ------------------------------------------------------------------------------------------------

_REVIEW_SELECT = (
    "SELECT r.*, e.patient_id, p.first_name, p.last_name, p.mrn FROM reviews r"
    " JOIN encounters e ON e.id = r.encounter_id JOIN patients p ON p.id = e.patient_id"
)


def review_dict(conn: sqlite3.Connection, row: Mapping[str, Any]) -> dict[str, Any]:
    reviewer = users.ref(conn, row["reviewer_id"]) or {
        "id": row["reviewer_id"], "name": row["reviewer_name"], "role": row["reviewer_role"], "initials": "??"}
    return {
        "id": row["id"], "encounter_id": row["encounter_id"], "patient_id": row["patient_id"],
        "patient_name": records.full_name(row), "mrn": row["mrn"], "target_type": row["target_type"],
        "target_id": row["target_id"], "decision": row["decision"], "notes": row["notes"],
        "modifications": util.loads(row["modifications_json"]), "reviewer": reviewer,
        "tier_at_review": row["tier_at_review"], "created_at": row["created_at"],
    }


def get_review(conn: sqlite3.Connection, review_id: int) -> dict[str, Any]:
    return review_dict(conn, conn.execute(_REVIEW_SELECT + " WHERE r.id = ?", (review_id,)).fetchone())


def list_reviews(
    conn: sqlite3.Connection, *, encounter_id: int | None = None, reviewer_id: int | None = None,
    target_type: str | None = None, decision: str | None = None, page: int = 1, page_size: int = 25,
) -> dict[str, Any]:
    where = util.Where()
    if encounter_id is not None:
        where.add("r.encounter_id = ?", encounter_id)
    if reviewer_id is not None:
        where.add("r.reviewer_id = ?", reviewer_id)
    if target_type:
        where.add("r.target_type = ?", target_type)
    if decision:
        where.add("r.decision = ?", decision)
    total = conn.execute("SELECT COUNT(*) FROM reviews r" + where.sql, where.params).fetchone()[0]
    rows = conn.execute(
        _REVIEW_SELECT + where.sql + " ORDER BY r.created_at DESC, r.id DESC LIMIT ? OFFSET ?",
        [*where.params, page_size, (page - 1) * page_size],
    ).fetchall()
    return util.page_envelope([review_dict(conn, row) for row in rows], total, page, page_size)


def _recent_reviews(conn: sqlite3.Connection, encounter_id: int, limit: int = 5) -> list[dict[str, Any]]:
    rows = conn.execute(
        _REVIEW_SELECT + " WHERE r.encounter_id = ? ORDER BY r.created_at DESC, r.id DESC LIMIT ?", (encounter_id, limit)
    ).fetchall()
    return [review_dict(conn, row) for row in rows]


# ---- queue ----------------------------------------------------------------------------------------------------

def queue(
    conn: sqlite3.Connection, actor: Mapping[str, Any], *, status: str = "pending", tiers: list[str] | None = None,
    departments: list[str] | None = None, target_types: list[str] | None = None, q: str | None = None,
    sort: str = "priority", page: int = 1, page_size: int = 25,
) -> dict[str, Any]:
    if status not in ("pending", "all"):
        raise BadRequest("status must be pending or all")
    where = util.Where().add("e.cohort = 'active'").add("e.current_assessment_id IS NOT NULL")
    where.add_in("e.effective_tier", tiers or [])
    where.add_in("e.department", departments or [])
    where.add_like(["p.first_name || ' ' || p.last_name", "p.mrn", "e.primary_diagnosis"], q)
    rows = worklist.base_rows(conn, where.sql, where.params)
    wanted = set(target_types or [])
    reviewed_ids = {row[0] for row in conn.execute("SELECT DISTINCT encounter_id FROM reviews")} if status == "all" else set()

    selected: list[dict[str, Any]] = []
    for row in rows:
        waiting: list[str] = []
        if row["flag_pending"] and (not wanted or "risk_flag" in wanted):
            waiting.append(row["assessment_created_at"])
        if row["plan_pending"] and (not wanted or "plan" in wanted):
            waiting.append(row["plan_created_at"])
        if row["pending_summaries"] and (not wanted or "discharge_summary" in wanted):
            waiting.append(row["summary_waiting_since"])
        if not waiting:
            ever_needed = row["encounter_id"] in reviewed_ids or scoring.review_required(row["risk_tier"]) \
                or scoring.review_required(row["effective_tier"])
            if status == "pending" or wanted or not ever_needed:
                continue
        row["waiting_since"] = min(waiting) if waiting else None
        selected.append(row)

    if sort == "waiting":
        selected.sort(key=lambda row: (row["waiting_since"] is None, row["waiting_since"] or "", -row["priority_score"]))
    else:
        selected.sort(key=lambda row: (row["waiting_since"] is None, -row["priority_score"], row["waiting_since"] or ""))
    start = (page - 1) * page_size
    items = [_queue_item(conn, actor, row) for row in selected[start:start + page_size]]
    return util.page_envelope(items, len(selected), page, page_size)


def _queue_item(conn: sqlite3.Connection, actor: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    encounter_id = row["encounter_id"]
    encounter = records.get_encounter_row(conn, encounter_id)
    patient = records.get_patient_row(conn, encounter["patient_id"])
    features = records.features_of(encounter)
    pending = pending_refs(conn, encounter_id)
    tier = encounter["effective_tier"]
    can_review = (any(may_review(actor, ref["target_type"], tier) for ref in pending) if pending
                  else actor.get("role") == "clinician")
    return {
        "encounter_id": encounter_id, "patient": records.patient_dict(patient),
        "encounter": records.encounter_dict(conn, encounter), "diagnoses": records.diagnoses(features),
        "medications": records.medications(features), "flags": records.flags(patient, features),
        "risk": scoring.current(conn, encounter_id), "plan": plans.current(conn, encounter_id),
        "discharge_summaries": summaries.for_encounter(conn, encounter_id, statuses=("draft",)),
        "pending": pending, "waiting_since": row["waiting_since"],
        "waiting_hours": util.hours_since(row["waiting_since"]), "priority_score": row["priority_score"],
        "recent_reviews": _recent_reviews(conn, encounter_id), "can_review": can_review,
    }


# ---- stats -------------------------------------------------------------------------------------------------------

def stats(conn: sqlite3.Connection) -> dict[str, Any]:
    by_tier = {tier: 0 for tier in RISK_TIERS}
    counts = {"risk_flag": 0, "plan": 0, "discharge_summary": 0}
    oldest: str | None = None
    queries = {
        "risk_flag": "SELECT e.effective_tier AS tier, COUNT(*) AS n, MIN(ra.created_at) AS oldest FROM risk_assessments ra"
                     " JOIN encounters e ON e.id = ra.encounter_id WHERE e.cohort = 'active' AND ra.is_current = 1"
                     " AND ra.review_status = 'pending' GROUP BY e.effective_tier",
        "plan": "SELECT e.effective_tier AS tier, COUNT(*) AS n, MIN(pl.created_at) AS oldest FROM intervention_plans pl"
                " JOIN encounters e ON e.id = pl.encounter_id WHERE e.cohort = 'active' AND pl.is_current = 1"
                " AND pl.status = 'pending_review' GROUP BY e.effective_tier",
        "discharge_summary": "SELECT e.effective_tier AS tier, COUNT(*) AS n, MIN(s.created_at) AS oldest"
                             " FROM discharge_summaries s JOIN encounters e ON e.id = s.encounter_id"
                             " WHERE e.cohort = 'active' AND s.is_current = 1 AND s.status = 'draft'"
                             " GROUP BY e.effective_tier",
    }
    for target_type, sql in queries.items():
        for row in conn.execute(sql):
            counts[target_type] += row["n"]
            if row["tier"] in by_tier:
                by_tier[row["tier"]] += row["n"]
            if row["oldest"] and (oldest is None or row["oldest"] < oldest):
                oldest = row["oldest"]
    week_ago = util.iso(util.now() - timedelta(days=7))
    decisions = {"approve": 0, "modify": 0, "reject": 0}
    for row in conn.execute("SELECT decision, COUNT(*) AS n FROM reviews WHERE created_at >= ? GROUP BY decision", (week_ago,)):
        decisions[row["decision"]] = row["n"]
    reviewed_today = conn.execute(
        "SELECT COUNT(*) FROM reviews WHERE created_at >= ?", (util.iso(util.now() - timedelta(hours=24)),)
    ).fetchone()[0]
    turnarounds = [
        row[0] for row in conn.execute(
            "SELECT (julianday(created_at) - julianday(target_created_at)) * 24.0 FROM reviews"
            " WHERE target_created_at IS NOT NULL AND created_at >= ?",
            (util.iso(util.now() - timedelta(days=30)),))
        if row[0] is not None and row[0] >= 0
    ]
    return {
        "pending_total": sum(counts.values()), "pending_risk_flags": counts["risk_flag"],
        "pending_plans": counts["plan"], "pending_summaries": counts["discharge_summary"],
        "pending_by_tier": by_tier, "reviewed_today": reviewed_today, "approved_7d": decisions["approve"],
        "modified_7d": decisions["modify"], "rejected_7d": decisions["reject"],
        "median_turnaround_hours": round(statistics.median(turnarounds), 1) if turnarounds else None,
        "oldest_pending_hours": util.hours_since(oldest),
    }
