"""Bed-capacity impact estimate and what-if simulator (API contract section 14).

    scope            = active worklist encounters (optionally one department), a 30-day discharge panel
    scale            = horizon_days / 30
    baseline         = scale * sum(p_i)
    targeted         = encounters whose effective_tier is in target_tiers
    avoided          = scale * coverage * relative_risk_reduction * sum(p_i over targeted)
    bed_days_avoided = avoided * avg_readmission_los_days
    cost_avoided     = bed_days_avoided * cost_per_bed_day
    programme_cost   = scale * coverage * count(targeted) * intervention_cost_per_patient
    net_savings      = cost_avoided - programme_cost
    roi              = net_savings / programme_cost            (null when programme_cost is 0)
    beds_freed       = bed_days_avoided / horizon_days

Every parameter is an assumption; all of them are echoed back and described in `assumptions`.
"""
from __future__ import annotations

import sqlite3
from typing import Any, Mapping

from app.common import catalog, codes
from app.config import settings
from app.contracts import RISK_TIERS
from app.services import records, util
from app.services.errors import ValidationFailed

DEFAULT_HORIZON_DAYS = 30
DEFAULT_COVERAGE = 0.8
DEFAULT_RRR = 0.20
DEFAULT_TARGET_TIERS = ("high", "critical")
DEFAULT_INTERVENTION_COST = 150.0
FALLBACK_READMISSION_LOS = 4.4


def _historical_los(conn: sqlite3.Connection) -> float:
    value = conn.execute("SELECT AVG(time_in_hospital) FROM encounters WHERE cohort = 'historical'").fetchone()[0]
    return round(float(value), 2) if value else FALLBACK_READMISSION_LOS


def resolve_params(conn: sqlite3.Connection, raw: Mapping[str, Any]) -> dict[str, Any]:
    errors: dict[str, str] = {}
    department = raw.get("department") or None
    if department is not None and department not in codes.DEPARTMENTS:
        errors["department"] = "is not a known department"

    def number(key: str, default: float, low: float, high: float) -> float:
        value = raw.get(key)
        if value is None:
            return default
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            errors[key] = f"must be a number between {low:g} and {high:g}"
            return default
        return float(value)

    horizon = number("horizon_days", DEFAULT_HORIZON_DAYS, 7, 365)
    coverage = number("coverage", DEFAULT_COVERAGE, 0, 1)
    rrr = number("relative_risk_reduction", DEFAULT_RRR, 0, 0.6)
    los = number("avg_readmission_los_days", _historical_los(conn), 0.5, 60)
    bed_day = number("cost_per_bed_day", settings.cost_per_bed_day, 0, 1_000_000)
    per_patient = number("intervention_cost_per_patient", DEFAULT_INTERVENTION_COST, 0, 100_000)
    tiers = raw.get("target_tiers")
    if tiers is None:
        tiers = list(DEFAULT_TARGET_TIERS)
    elif not isinstance(tiers, list) or any(tier not in RISK_TIERS for tier in tiers):
        errors["target_tiers"] = f"must be a list drawn from {', '.join(RISK_TIERS)}"
        tiers = list(DEFAULT_TARGET_TIERS)
    if errors:
        raise ValidationFailed(errors)
    return {
        "department": department, "horizon_days": int(round(horizon)), "coverage": coverage,
        "relative_risk_reduction": rrr, "target_tiers": [tier for tier in RISK_TIERS if tier in tiers],
        "avg_readmission_los_days": los, "cost_per_bed_day": bed_day, "intervention_cost_per_patient": per_patient,
    }


def _scenario(baseline: float, avoided: float, programme_cost: float, params: Mapping[str, Any]) -> dict[str, Any]:
    bed_days = avoided * params["avg_readmission_los_days"]
    cost_avoided = bed_days * params["cost_per_bed_day"]
    net = cost_avoided - programme_cost
    return {
        "expected_readmissions": round(baseline - avoided, 2), "readmissions_avoided": round(avoided, 2),
        "bed_days_avoided": round(bed_days, 1), "beds_freed": round(bed_days / params["horizon_days"], 2),
        "cost_avoided": round(cost_avoided, 2), "programme_cost": round(programme_cost, 2),
        "net_savings": round(net, 2), "roi": round(net / programme_cost, 2) if programme_cost > 0 else None,
    }


def simulate(conn: sqlite3.Connection, raw: Mapping[str, Any]) -> dict[str, Any]:
    params = resolve_params(conn, raw)
    scale = params["horizon_days"] / 30.0
    coverage, rrr, tiers = params["coverage"], params["relative_risk_reduction"], set(params["target_tiers"])

    where = util.Where().add(records.WORKLIST_SCOPE, records.window_start()).add("e.risk_probability IS NOT NULL")
    if params["department"]:
        where.add("e.department = ?", params["department"])
    rows = conn.execute(
        "SELECT e.id, e.department, e.effective_tier, e.risk_probability FROM encounters e" + where.sql, where.params
    ).fetchall()

    probability_all = sum(row["risk_probability"] for row in rows)
    targeted = [row for row in rows if row["effective_tier"] in tiers]
    probability_targeted = sum(row["risk_probability"] for row in targeted)
    baseline = scale * probability_all
    avoided = scale * coverage * rrr * probability_targeted
    programme_cost = scale * coverage * len(targeted) * params["intervention_cost_per_patient"]
    baseline_bed_days = baseline * params["avg_readmission_los_days"]

    # The same arithmetic on what is actually approved in the system.
    plan_types: dict[int, list[str]] = {}
    plan_cost: dict[int, float] = {}
    ids = [row["id"] for row in rows]
    if ids:
        for item in conn.execute(
            "SELECT i.encounter_id, i.type FROM interventions i JOIN intervention_plans pl ON pl.id = i.plan_id"
            " WHERE pl.status IN ('approved','modified') AND i.status IN ('approved','in_progress','completed')"
            f" AND i.encounter_id IN ({','.join('?' for _ in ids)})", ids):
            plan_types.setdefault(item["encounter_id"], []).append(item["type"])
            catalog_item = catalog.CATALOG_BY_TYPE.get(item["type"])
            plan_cost[item["encounter_id"]] = plan_cost.get(item["encounter_id"], 0.0) + (
                catalog_item["est_cost"] if catalog_item else 0.0)
    probability_by_id = {row["id"]: row["risk_probability"] for row in rows}
    current_avoided = scale * sum(probability_by_id[encounter_id] * catalog.combined_rrr(types)
                                  for encounter_id, types in plan_types.items())
    current = _scenario(baseline, current_avoided, scale * sum(plan_cost.values()), params)
    current["patients_with_active_plan"] = len(plan_types)

    occupancy = {row["name"]: row for row in conn.execute("SELECT name, beds, baseline_occupancy FROM departments")}
    by_department: dict[str, dict[str, float]] = {}
    for row in rows:
        entry = by_department.setdefault(row["department"], {"patients": 0, "targeted": 0, "p_all": 0.0, "p_target": 0.0})
        entry["patients"] += 1
        entry["p_all"] += row["risk_probability"]
        if row["effective_tier"] in tiers:
            entry["targeted"] += 1
            entry["p_target"] += row["risk_probability"]
    department_rows = []
    for name in codes.DEPARTMENTS:
        entry = by_department.get(name)
        if entry is None:
            continue
        info = occupancy.get(name)
        beds = info["beds"] if info else codes.DEPARTMENT_BEDS.get(name, 0)
        base_occupancy = info["baseline_occupancy"] if info else 0.85
        dept_avoided = scale * coverage * rrr * entry["p_target"]
        dept_bed_days = dept_avoided * params["avg_readmission_los_days"]
        freed = dept_bed_days / params["horizon_days"]
        department_rows.append({
            "department": name, "beds": beds, "patients": int(entry["patients"]),
            "targeted_patients": int(entry["targeted"]), "baseline_readmissions": round(scale * entry["p_all"], 2),
            "readmissions_avoided": round(dept_avoided, 2), "bed_days_avoided": round(dept_bed_days, 1),
            "cost_avoided": round(dept_bed_days * params["cost_per_bed_day"], 2),
            "baseline_occupancy": round(base_occupancy, 3),
            "projected_occupancy": round(max(0.0, base_occupancy - (freed / beds if beds else 0.0)), 4),
        })
    by_tier = []
    for tier in RISK_TIERS:
        members = [row for row in rows if row["effective_tier"] == tier]
        probability = sum(row["risk_probability"] for row in members)
        by_tier.append({
            "tier": tier, "patients": len(members), "baseline_readmissions": round(scale * probability, 2),
            "readmissions_avoided": round(scale * coverage * rrr * probability, 2) if tier in tiers else 0.0,
        })
    sensitivity = []
    for step in range(0, 11):
        level = step / 10.0
        level_avoided = scale * level * rrr * probability_targeted
        level_bed_days = level_avoided * params["avg_readmission_los_days"]
        level_cost = scale * level * len(targeted) * params["intervention_cost_per_patient"]
        sensitivity.append({
            "coverage": level, "readmissions_avoided": round(level_avoided, 2), "bed_days_avoided": round(level_bed_days, 1),
            "net_savings": round(level_bed_days * params["cost_per_bed_day"] - level_cost, 2),
        })
    currency = settings.currency
    assumptions = [
        f"Scope: {len(rows)} active encounters (inpatients and patients inside the 30-day follow-up window)"
        + (f" in {params['department']}" if params["department"] else " across all departments")
        + ", treated as a representative 30-day discharge panel.",
        f"Horizon: {params['horizon_days']} days, so every 30-day quantity is scaled by {scale:.2f}.",
        "Expected readmissions with no programme = sum of the model's calibrated 30-day readmission probabilities.",
        f"Programme targets the {', '.join(params['target_tiers']) or 'no'} tier(s); {coverage:.0%} of targeted "
        "patients are assumed to receive it (coverage).",
        f"ASSUMED relative risk reduction for covered patients: {rrr:.0%}. This is a planning assumption, not a "
        "measured effect.",
        f"Average length of a readmission stay: {params['avg_readmission_los_days']:g} days"
        " (default = mean length of stay of the historical cohort).",
        f"Cost per bed-day: {currency} {params['cost_per_bed_day']:,.0f}; programme cost per covered patient: "
        f"{currency} {params['intervention_cost_per_patient']:,.0f} (synthetic planning figures).",
        "Beds freed = bed-days avoided / horizon days (average beds released over the horizon).",
        "Department occupancy uses synthetic bed counts and synthetic baseline occupancy.",
        "'Current plans' applies the same arithmetic to plans already approved in the system, using the catalog's "
        f"ASSUMED per-intervention effects combined multiplicatively and capped at {catalog.MAX_COMBINED_RRR:.0%}.",
    ]
    return {
        "params": params, "currency": currency, "patients_in_scope": len(rows), "targeted_patients": len(targeted),
        "baseline_readmissions": round(baseline, 2), "baseline_bed_days": round(baseline_bed_days, 1),
        "baseline_cost": round(baseline_bed_days * params["cost_per_bed_day"], 2),
        "scenario": _scenario(baseline, avoided, programme_cost, params), "current_plans": current,
        "by_department": department_rows, "by_tier": by_tier, "sensitivity": sensitivity, "assumptions": assumptions,
    }
