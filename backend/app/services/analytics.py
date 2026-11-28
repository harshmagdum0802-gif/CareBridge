"""Dashboard analytics, computed with SQL (API contract section 13).

Historical analytics use the `historical` cohort (real dataset outcomes, synthetic dates).
Operational counters use the active worklist: inpatients plus patients inside the 30-day window.
"""
from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from app.common import catalog, codes
from app.contracts import DRIVER_FEATURES, MODIFIABLE_DRIVER_FEATURES, RISK_TIERS
from app.services import ml_adapter, records, users, util
from app.services.errors import ApiError, BadRequest

TRENDS_NOTE = ("Calendar dates are synthetic (the public dataset has none); encounters are spread over the last "
               "12 months in source order. Outcomes are the real dataset labels.")
EFFECTIVENESS_NOTE = (
    "Observational comparison on SYNTHETIC intervention records: it does not show a causal effect. "
    "'Estimated readmissions avoided' is a modelled figure: predicted probability multiplied by the ASSUMED "
    "relative risk reduction of each completed intervention type."
)
_ACTIVE = records.WORKLIST_SCOPE


def _dept(where: util.Where, departments: list[str] | None, column: str = "e.department") -> util.Where:
    return where.add_in(column, departments or [])


def _active_where(departments: list[str] | None) -> util.Where:
    return _dept(util.Where().add(_ACTIVE, records.window_start()), departments)


# ---- KPIs -------------------------------------------------------------------------------------------------

def kpis(conn: sqlite3.Connection, departments: list[str] | None = None) -> dict[str, Any]:
    hist = _dept(util.Where().add("e.cohort = 'historical' AND e.outcome != 'unknown'"), departments)
    overall = conn.execute(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN e.outcome = 'readmitted_30d' THEN 1 ELSE 0 END) AS readmitted,"
        " MAX(e.discharge_date) AS last_date FROM encounters e" + hist.sql, hist.params).fetchone()
    delta = None
    if overall["last_date"]:
        cut_1 = util.add_days(overall["last_date"], -30)
        cut_2 = util.add_days(overall["last_date"], -60)
        windows = conn.execute(
            "SELECT SUM(CASE WHEN e.discharge_date > ? THEN 1 ELSE 0 END) AS n_last,"
            " SUM(CASE WHEN e.discharge_date > ? AND e.outcome = 'readmitted_30d' THEN 1 ELSE 0 END) AS r_last,"
            " SUM(CASE WHEN e.discharge_date > ? AND e.discharge_date <= ? THEN 1 ELSE 0 END) AS n_prior,"
            " SUM(CASE WHEN e.discharge_date > ? AND e.discharge_date <= ? AND e.outcome = 'readmitted_30d' THEN 1 ELSE 0 END) AS r_prior"
            " FROM encounters e" + hist.sql,
            [cut_1, cut_1, cut_2, cut_1, cut_2, cut_1, *hist.params]).fetchone()
        if windows["n_last"] and windows["n_prior"]:
            delta = round(windows["r_last"] / windows["n_last"] - windows["r_prior"] / windows["n_prior"], 4)

    active = _active_where(departments)
    row = conn.execute(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN e.status = 'inpatient' THEN 1 ELSE 0 END) AS inpatients,"
        " SUM(CASE WHEN e.status = 'discharged' THEN 1 ELSE 0 END) AS in_window,"
        " SUM(CASE WHEN e.effective_tier IN ('high','critical') THEN 1 ELSE 0 END) AS high_risk,"
        " SUM(CASE WHEN e.effective_tier = 'critical' THEN 1 ELSE 0 END) AS critical,"
        " AVG(e.risk_probability) AS avg_risk, SUM(e.risk_probability) AS expected,"
        " SUM(CASE WHEN e.risk_review_status = 'pending' THEN 1 ELSE 0 END) AS pending_flags,"
        " SUM(CASE WHEN e.effective_tier IN ('high','critical') AND EXISTS (SELECT 1 FROM intervention_plans pl"
        "   WHERE pl.encounter_id = e.id AND pl.status IN ('approved','modified')) THEN 1 ELSE 0 END) AS covered,"
        " SUM((SELECT COUNT(*) FROM intervention_plans pl WHERE pl.encounter_id = e.id AND pl.is_current = 1"
        "   AND pl.status = 'pending_review')) AS pending_plans,"
        " SUM((SELECT COUNT(*) FROM discharge_summaries s WHERE s.encounter_id = e.id AND s.is_current = 1"
        "   AND s.status = 'draft')) AS pending_summaries"
        " FROM encounters e" + active.sql, active.params).fetchone()

    task_where = _dept(util.Where(), departments)
    now_text = util.now_iso()
    month_ago = util.iso(util.now() - timedelta(days=30))
    tasks = conn.execute(
        "SELECT SUM(CASE WHEN t.status IN ('pending','in_progress') THEN 1 ELSE 0 END) AS open,"
        " SUM(CASE WHEN t.status IN ('pending','in_progress') AND t.due_at < ? THEN 1 ELSE 0 END) AS overdue,"
        " SUM(CASE WHEN t.status = 'completed' AND t.completed_at >= ? THEN 1 ELSE 0 END) AS completed,"
        " SUM(CASE WHEN t.status = 'missed' AND t.updated_at >= ? THEN 1 ELSE 0 END) AS missed"
        " FROM followup_tasks t JOIN encounters e ON e.id = t.encounter_id" + task_where.sql,
        [now_text, month_ago, month_ago, *task_where.params]).fetchone()
    reminder_where = _dept(util.Where().add("r.status = 'sent' AND r.sent_at >= ?",
                                            util.iso(util.now() - timedelta(days=7))), departments)
    reminders_sent = conn.execute(
        "SELECT COUNT(*) FROM reminders r JOIN encounters e ON e.id = r.encounter_id" + reminder_where.sql,
        reminder_where.params).fetchone()[0]
    run_where = _dept(util.Where(), departments)
    agent_runs_total = conn.execute(
        "SELECT COUNT(*) FROM agent_runs a JOIN encounters e ON e.id = a.encounter_id" + run_where.sql,
        run_where.params).fetchone()[0]
    high_risk = row["high_risk"] or 0
    completed, missed = tasks["completed"] or 0, tasks["missed"] or 0
    return {
        "readmission_rate": {"value": util.ratio(overall["readmitted"] or 0, overall["n"] or 0),
                             "delta_vs_prior": delta, "good_direction": "down"},
        "historical_discharges": overall["n"] or 0,
        "active_patients": row["n"] or 0, "inpatients": row["inpatients"] or 0,
        "in_followup_window": row["in_window"] or 0,
        "high_risk_active": {"value": high_risk, "delta_vs_prior": None, "good_direction": "neutral"},
        "critical_active": row["critical"] or 0,
        "avg_risk_active": round(row["avg_risk"] or 0.0, 4),
        "pending_reviews": {"value": (row["pending_flags"] or 0) + (row["pending_plans"] or 0) + (row["pending_summaries"] or 0),
                            "delta_vs_prior": None, "good_direction": "down"},
        "open_tasks": tasks["open"] or 0,
        "overdue_tasks": {"value": tasks["overdue"] or 0, "delta_vs_prior": None, "good_direction": "down"},
        "followup_completion_rate": util.ratio_or_none(completed, completed + missed),
        "plan_coverage_high_risk": util.ratio(row["covered"] or 0, high_risk),
        "expected_readmissions_active": round(row["expected"] or 0.0, 2),
        "reminders_sent_7d": reminders_sent, "agent_runs_total": agent_runs_total, "as_of": now_text,
    }


# ---- trends -------------------------------------------------------------------------------------------------

def _point(period: str, discharges: int, readmissions: int, probability_sum: float) -> dict[str, Any]:
    return {"period": period, "discharges": discharges, "readmissions": readmissions,
            "rate": util.ratio(readmissions, discharges), "predicted_rate": util.ratio(probability_sum, discharges)}


def readmission_trends(conn: sqlite3.Connection, months: int = 12, departments: list[str] | None = None) -> dict[str, Any]:
    months = max(1, min(13, months))
    where = _dept(util.Where().add("e.cohort = 'historical' AND e.outcome != 'unknown' AND e.discharge_date IS NOT NULL"),
                  departments)
    rows = conn.execute(
        "SELECT substr(e.discharge_date, 1, 7) AS period, e.department, COUNT(*) AS discharges,"
        " SUM(CASE WHEN e.outcome = 'readmitted_30d' THEN 1 ELSE 0 END) AS readmissions,"
        " SUM(COALESCE(e.risk_probability, 0)) AS probability_sum"
        " FROM encounters e" + where.sql + " GROUP BY period, e.department", where.params).fetchall()
    periods = sorted({row["period"] for row in rows})[-months:]
    overall: dict[str, list[float]] = {period: [0, 0, 0.0] for period in periods}
    by_department: dict[str, dict[str, list[float]]] = {}
    for row in rows:
        if row["period"] not in overall:
            continue
        for bucket in (overall[row["period"]],
                       by_department.setdefault(row["department"], {p: [0, 0, 0.0] for p in periods})[row["period"]]):
            bucket[0] += row["discharges"]
            bucket[1] += row["readmissions"]
            bucket[2] += row["probability_sum"]
    ordered = sorted(by_department, key=lambda name: -sum(values[0] for values in by_department[name].values()))
    return {
        "periods": periods,
        "overall": [_point(period, int(v[0]), int(v[1]), v[2]) for period, v in overall.items()],
        "by_department": [
            {"department": name, "points": [_point(period, int(v[0]), int(v[1]), v[2])
                                            for period, v in by_department[name].items()]}
            for name in ordered
        ],
        "note": TRENDS_NOTE,
    }


def departments(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    historical = {row["department"]: row for row in conn.execute(
        "SELECT e.department, COUNT(*) AS discharges,"
        " SUM(CASE WHEN e.outcome = 'readmitted_30d' THEN 1 ELSE 0 END) AS readmissions,"
        " AVG(e.risk_probability) AS avg_risk, AVG(e.time_in_hospital) AS avg_los"
        " FROM encounters e WHERE e.cohort = 'historical' AND e.outcome != 'unknown' GROUP BY e.department")}
    trends = {item["department"]: item["points"] for item in readmission_trends(conn, 13)["by_department"]}
    active = {row["department"]: row for row in conn.execute(
        "SELECT e.department, COUNT(*) AS n,"
        " SUM(CASE WHEN e.effective_tier IN ('high','critical') THEN 1 ELSE 0 END) AS high_risk,"
        " SUM(CASE WHEN e.effective_tier = 'critical' THEN 1 ELSE 0 END) AS critical,"
        " SUM(CASE WHEN e.risk_review_status = 'pending' THEN 1 ELSE 0 END"
        "   + (SELECT COUNT(*) FROM intervention_plans pl WHERE pl.encounter_id = e.id AND pl.is_current = 1 AND pl.status = 'pending_review')"
        "   + (SELECT COUNT(*) FROM discharge_summaries s WHERE s.encounter_id = e.id AND s.is_current = 1 AND s.status = 'draft')) AS pending,"
        " SUM((SELECT COUNT(*) FROM followup_tasks t WHERE t.encounter_id = e.id AND t.status IN ('pending','in_progress')"
        "   AND t.due_at < ?)) AS overdue"
        f" FROM encounters e WHERE {_ACTIVE} GROUP BY e.department", (util.now_iso(), records.window_start()))}
    beds = {row["name"]: row["beds"] for row in conn.execute("SELECT name, beds FROM departments")}
    result = []
    for name in codes.DEPARTMENTS:
        h, a = historical.get(name), active.get(name)
        points = trends.get(name, [])
        trend_delta = None
        if len(points) >= 6:
            recent, prior = points[-3:], points[-6:-3]
            n_recent, n_prior = sum(p["discharges"] for p in recent), sum(p["discharges"] for p in prior)
            if n_recent >= 20 and n_prior >= 20:
                trend_delta = round(sum(p["readmissions"] for p in recent) / n_recent
                                    - sum(p["readmissions"] for p in prior) / n_prior, 4)
        result.append({
            "department": name, "beds": beds.get(name, codes.DEPARTMENT_BEDS.get(name, 0)),
            "discharges": h["discharges"] if h else 0, "readmissions": (h["readmissions"] or 0) if h else 0,
            "readmission_rate": util.ratio(h["readmissions"] or 0, h["discharges"]) if h else 0.0,
            "avg_predicted_risk": round(h["avg_risk"] or 0.0, 4) if h else 0.0,
            "avg_length_of_stay": round(h["avg_los"] or 0.0, 2) if h else 0.0, "trend_delta": trend_delta,
            "active_patients": a["n"] if a else 0, "high_risk_active": (a["high_risk"] or 0) if a else 0,
            "critical_active": (a["critical"] or 0) if a else 0, "pending_reviews": (a["pending"] or 0) if a else 0,
            "overdue_tasks": (a["overdue"] or 0) if a else 0,
        })
    return result


# ---- risk distribution and drivers ----------------------------------------------------------------------------

def _cohort_where(cohort: str, departments: list[str] | None) -> util.Where:
    if cohort == "active":
        where = util.Where().add(_ACTIVE, records.window_start())
    elif cohort == "historical":
        where = util.Where().add("e.cohort = 'historical'")
    else:
        raise BadRequest("cohort must be active or historical")
    return _dept(where.add("e.risk_probability IS NOT NULL"), departments)


def risk_distribution(conn: sqlite3.Connection, cohort: str = "active", departments: list[str] | None = None) -> dict[str, Any]:
    where = _cohort_where(cohort, departments)
    try:
        thresholds = ml_adapter.thresholds()
    except ApiError:
        thresholds = {"moderate": 0.0, "high": 0.0, "critical": 0.0}

    def tier_of(probability: float) -> str:
        if probability >= thresholds["critical"]:
            return "critical"
        if probability >= thresholds["high"]:
            return "high"
        return "moderate" if probability >= thresholds["moderate"] else "low"

    tiers = {row["tier"]: row for row in conn.execute(
        "SELECT e.effective_tier AS tier, COUNT(*) AS n, AVG(e.risk_probability) AS avg_probability"
        " FROM encounters e" + where.sql + " GROUP BY e.effective_tier", where.params)}
    total = sum(row["n"] for row in tiers.values())
    width = 0.02
    bins = {row["bin"]: row["n"] for row in conn.execute(
        "SELECT CAST(e.risk_probability / ? AS INTEGER) AS bin, COUNT(*) AS n FROM encounters e" + where.sql
        + " GROUP BY bin", [width, *where.params])}
    last_bin = max(bins) if bins else 0
    histogram = [
        {"bin_lower": round(index * width, 4), "bin_upper": round((index + 1) * width, 4), "count": bins.get(index, 0),
         "tier": tier_of(index * width + width / 2)}
        for index in range(0, min(49, max(last_bin, 14)) + 1)
    ]
    by_department: dict[str, dict[str, Any]] = {}
    for row in conn.execute(
        "SELECT e.department, e.effective_tier AS tier, COUNT(*) AS n FROM encounters e" + where.sql
        + " GROUP BY e.department, e.effective_tier", where.params):
        entry = by_department.setdefault(row["department"], {"department": row["department"], **{t: 0 for t in RISK_TIERS}})
        if row["tier"] in RISK_TIERS:
            entry[row["tier"]] = row["n"]
    return {
        "cohort": cohort, "total": total,
        "by_tier": [
            {"tier": tier, "count": tiers[tier]["n"] if tier in tiers else 0,
             "share_pct": round(100.0 * (tiers[tier]["n"] if tier in tiers else 0) / total, 1) if total else 0.0,
             "avg_probability": round(tiers[tier]["avg_probability"] or 0.0, 4) if tier in tiers else 0.0}
            for tier in RISK_TIERS
        ],
        "histogram": histogram,
        "by_department": sorted(by_department.values(), key=lambda entry: -(entry["high"] + entry["critical"])),
        "thresholds": thresholds,
    }


def top_drivers(conn: sqlite3.Connection, tiers: list[str] | None = None, departments: list[str] | None = None,
                limit: int = 10, cohort: str = "active") -> list[dict[str, Any]]:
    where = _cohort_where(cohort, departments)
    where.add_in("e.effective_tier", tiers or ["high", "critical"])
    total = conn.execute("SELECT COUNT(*) FROM encounters e" + where.sql, where.params).fetchone()[0]
    rows = conn.execute(
        "WITH ranked AS ("
        " SELECT d.feature, d.label, d.contribution,"
        "  ROW_NUMBER() OVER (PARTITION BY d.assessment_id ORDER BY d.rank) AS position"
        " FROM risk_drivers d JOIN encounters e ON e.current_assessment_id = d.assessment_id"
        + where.sql + " AND d.direction = 'increases')"
        " SELECT feature, MIN(label) AS label, COUNT(*) AS patients, AVG(contribution) AS avg_contribution"
        " FROM ranked WHERE position <= 3 GROUP BY feature ORDER BY patients DESC, avg_contribution DESC LIMIT ?",
        [*where.params, max(1, min(50, limit))]).fetchall()
    return [
        {"feature": row["feature"], "label": row["label"], "category": DRIVER_FEATURES.get(row["feature"], "clinical"),
         "modifiable": row["feature"] in MODIFIABLE_DRIVER_FEATURES, "patients": row["patients"],
         "share_pct": round(100.0 * row["patients"] / total, 1) if total else 0.0,
         "avg_contribution": round(row["avg_contribution"], 4)}
        for row in rows
    ]


# ---- interventions and workload -------------------------------------------------------------------------------

def intervention_effectiveness(conn: sqlite3.Connection, departments: list[str] | None = None) -> dict[str, Any]:
    dept = _dept(util.Where(), departments)
    dept_sql = (" AND " + " AND ".join(dept.clauses)) if dept.clauses else ""
    status_rows = {row["type"]: row for row in conn.execute(
        "SELECT i.type,"
        " SUM(CASE WHEN i.status = 'proposed' THEN 1 ELSE 0 END) AS proposed,"
        " SUM(CASE WHEN i.status IN ('approved','in_progress') THEN 1 ELSE 0 END) AS approved,"
        " SUM(CASE WHEN i.status = 'completed' THEN 1 ELSE 0 END) AS completed,"
        " SUM(CASE WHEN i.status IN ('cancelled','rejected') THEN 1 ELSE 0 END) AS dropped"
        " FROM interventions i JOIN encounters e ON e.id = i.encounter_id WHERE e.cohort = 'active'" + dept_sql
        + " GROUP BY i.type", dept.params)}
    acceptance = {row["type"]: row for row in conn.execute(
        "SELECT i.type, COUNT(*) AS reviewed, SUM(CASE WHEN i.status != 'rejected' THEN 1 ELSE 0 END) AS kept"
        " FROM interventions i JOIN intervention_plans pl ON pl.id = i.plan_id JOIN encounters e ON e.id = i.encounter_id"
        " WHERE e.cohort = 'active' AND i.source IN ('rules','agent') AND pl.reviewed_at IS NOT NULL" + dept_sql
        + " GROUP BY i.type", dept.params)}
    with_rows = {row["type"]: row for row in conn.execute(
        "SELECT x.type, COUNT(*) AS n, SUM(CASE WHEN e.outcome = 'readmitted_30d' THEN 1 ELSE 0 END) AS readmitted,"
        " SUM(e.risk_probability) AS probability_sum"
        " FROM (SELECT DISTINCT i.encounter_id, i.type FROM interventions i WHERE i.status = 'completed') x"
        " JOIN encounters e ON e.id = x.encounter_id WHERE e.cohort = 'historical' AND e.outcome != 'unknown'" + dept_sql
        + " GROUP BY x.type", dept.params)}
    high = conn.execute(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN e.outcome = 'readmitted_30d' THEN 1 ELSE 0 END) AS readmitted"
        " FROM encounters e WHERE e.cohort = 'historical' AND e.outcome != 'unknown'"
        " AND e.effective_tier IN ('high','critical')" + dept_sql, dept.params).fetchone()
    avoided_active = {row["type"]: row["probability_sum"] for row in conn.execute(
        "SELECT x.type, SUM(e.risk_probability) AS probability_sum"
        " FROM (SELECT DISTINCT i.encounter_id, i.type FROM interventions i WHERE i.status = 'completed') x"
        " JOIN encounters e ON e.id = x.encounter_id WHERE e.cohort = 'active'" + dept_sql + " GROUP BY x.type",
        dept.params)}
    rows = []
    totals = {"proposed": 0, "approved": 0, "completed": 0, "estimated_readmissions_avoided": 0.0}
    for item in catalog.INTERVENTION_CATALOG:
        key = item["type"]
        status = status_rows.get(key)
        proposed, approved = (status["proposed"] or 0, status["approved"] or 0) if status else (0, 0)
        completed, dropped = (status["completed"] or 0, status["dropped"] or 0) if status else (0, 0)
        with_row = with_rows.get(key)
        n_with = with_row["n"] if with_row else 0
        r_with = (with_row["readmitted"] or 0) if with_row else 0
        n_without = max(0, (high["n"] or 0) - n_with)
        r_without = max(0, (high["readmitted"] or 0) - r_with)
        probability_sum = ((with_row["probability_sum"] or 0.0) if with_row else 0.0) + (avoided_active.get(key) or 0.0)
        avoided = round(probability_sum * item["assumed_rrr"], 2)
        accepted = acceptance.get(key)
        rows.append({
            "type": key, "label": item["label"], "category": item["category"], "proposed": proposed,
            "approved": approved, "completed": completed, "cancelled_or_rejected": dropped,
            "completion_rate": util.ratio_or_none(completed, approved + completed),
            "clinician_acceptance_rate": util.ratio_or_none(accepted["kept"] or 0, accepted["reviewed"]) if accepted else None,
            "readmit_rate_with": util.ratio_or_none(r_with, n_with),
            "readmit_rate_without": util.ratio_or_none(r_without, n_without),
            "n_with": n_with, "n_without": n_without, "assumed_rrr": item["assumed_rrr"],
            "estimated_readmissions_avoided": avoided,
        })
        totals["proposed"] += proposed
        totals["approved"] += approved
        totals["completed"] += completed
        totals["estimated_readmissions_avoided"] += avoided
    totals["estimated_readmissions_avoided"] = round(totals["estimated_readmissions_avoided"], 2)
    return {"rows": rows, "totals": totals, "note": EFFECTIVENESS_NOTE}


def coordinator_workload(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    now_text, today = util.now_iso(), util.today_iso()
    week_ago = util.iso(util.now() - timedelta(days=7))
    patients = {row["coordinator_id"]: row for row in conn.execute(
        "SELECT e.coordinator_id, COUNT(*) AS n,"
        " SUM(CASE WHEN e.effective_tier IN ('high','critical') THEN 1 ELSE 0 END) AS high_risk"
        f" FROM encounters e WHERE {_ACTIVE} AND e.coordinator_id IS NOT NULL GROUP BY e.coordinator_id",
        (records.window_start(),))}
    tasks = {row["assigned_to"]: row for row in conn.execute(
        "SELECT t.assigned_to, SUM(CASE WHEN t.status IN ('pending','in_progress') THEN 1 ELSE 0 END) AS open,"
        " SUM(CASE WHEN t.status IN ('pending','in_progress') AND t.due_at < ? THEN 1 ELSE 0 END) AS overdue,"
        " SUM(CASE WHEN t.status IN ('pending','in_progress') AND substr(t.due_at, 1, 10) = ? THEN 1 ELSE 0 END) AS due_today,"
        " SUM(CASE WHEN t.status = 'completed' AND t.completed_at >= ? THEN 1 ELSE 0 END) AS completed_7d"
        " FROM followup_tasks t WHERE t.assigned_to IS NOT NULL GROUP BY t.assigned_to", (now_text, today, week_ago))}
    minutes: dict[int, int] = {}
    for row in conn.execute(
        "SELECT assigned_to, type, COUNT(*) AS n FROM followup_tasks WHERE status IN ('pending','in_progress')"
        " AND assigned_to IS NOT NULL GROUP BY assigned_to, type"):
        item = catalog.CATALOG_BY_TYPE.get(row["type"])
        minutes[row["assigned_to"]] = minutes.get(row["assigned_to"], 0) + row["n"] * (item["est_minutes"] if item else 15)
    result = []
    for user in users.list_users(conn, "coordinator"):
        p, t = patients.get(user["id"]), tasks.get(user["id"])
        result.append({
            "coordinator": users.ref(conn, user["id"]), "assigned_patients": p["n"] if p else 0,
            "high_risk_patients": (p["high_risk"] or 0) if p else 0, "open_tasks": (t["open"] or 0) if t else 0,
            "overdue_tasks": (t["overdue"] or 0) if t else 0, "due_today": (t["due_today"] or 0) if t else 0,
            "completed_7d": (t["completed_7d"] or 0) if t else 0, "open_minutes": minutes.get(user["id"], 0),
        })
    return result
