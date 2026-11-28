"""Database seeding (ARCHITECTURE section 4). Used by scripts/seed.py and by app start-up.

Clinical features and historical outcomes come from the held-out test split of the public
dataset; identities, dates and all demo activity are synthetic. Demo activity is created through
the same service functions the API uses, with a back-dated clock, so the audit trail is real.
"""
from __future__ import annotations

import csv
import random
import sqlite3
import time
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from app.common import catalog, codes
from app.config import settings
from app.db import database
from app.services import (agent_runs, ai_adapter, audit, followups, identity, ml_adapter, plans, records, reminders,
                          reviews, scoring, summaries, users, util)
from app.services.context import build_patient_context
from app.services.errors import ApiError, ModelUnavailable

Log = Callable[[str], None]

_APPROVE_NOTES = ("Agree with the plan as drafted.", "Reviewed with the ward team; proceed.",
                  "Plan appropriate for this patient.", "Confirmed after chart review.", None, None)
_MODIFY_NOTES = ("Family will be at home for the first two weeks: reduced the home-care component.",
                 "Adjusted to the patient's stated preferences at the bedside.",
                 "Added closer monitoring given the recent regimen change.",
                 "Simplified the plan: patient already under community nursing.")
_REJECT_PLAN_NOTES = ("Patient is transferring to a rehabilitation facility; the facility team will plan follow-up.",
                      "Plan does not reflect the palliative goals agreed with the family. Please redraft.")
_DISMISS_NOTES = ("Prior admissions were planned chemotherapy cycles, not unplanned readmissions.",
                  "Admissions last year were elective staged procedures; clinical risk is lower than scored.",
                  "Now discharged to a facility with on-site nursing; manage as moderate risk.")
_OUTCOME_NOTES: dict[str, tuple[str, ...]] = {
    "reached_stable": ("Feeling well, medications collected and understood, appointment confirmed.",
                       "No new symptoms. Taking medications as prescribed.",
                       "Stable. Reviewed warning signs; patient repeated them back correctly."),
    "reached_issue_resolved": ("Had not collected one prescription; pharmacy contacted and resolved.",
                               "Confused about the changed dose; clarified against the discharge prescription.",
                               "Transport to the clinic was a problem; arranged a community ride."),
    "appointment_booked": ("Follow-up visit booked and confirmed with the patient.",
                           "Appointment booked; reminder sent to the caregiver."),
    "completed_other": ("Completed as planned.", "Done; documented in the care record."),
    "escalated_to_clinician": ("Reports increasing breathlessness since yesterday; escalated to the attending.",
                               "Blood sugar readings repeatedly high; escalated for same-day advice."),
    "declined": ("Patient declined the service for now; will call if anything changes.",),
}
_OUTCOME_WEIGHTS = (("reached_stable", 52), ("reached_issue_resolved", 16), ("appointment_booked", 13),
                    ("completed_other", 9), ("escalated_to_clinician", 5), ("declined", 5))


class SeedError(ApiError):
    status, code = 500, "internal_error"


def _utc(day: str, hour: float) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc) + timedelta(hours=hour)


def _clamp_past(moment: datetime) -> datetime:
    """Simulated activity never happens in the future."""
    limit = datetime.now(timezone.utc) - timedelta(minutes=2)
    return min(moment, limit)


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [row for row in csv.DictReader(handle)]


def _usable(row: Mapping[str, str]) -> bool:
    try:
        return int(row.get("discharge_disposition_id") or 0) not in codes.EXCLUDED_DISCHARGE_DISPOSITIONS
    except ValueError:
        return False


def _sample(rows: list[dict[str, str]], rng: random.Random, n_historical: int, n_inpatient: int,
            n_post: int) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    """Three random samples of encounters, disjoint by patient (one active encounter per patient)."""
    shuffled = sorted(rows, key=lambda row: int(row["encounter_id"]))
    rng.shuffle(shuffled)
    n_patients = len({row["patient_nbr"] for row in rows})
    n_active = min(n_inpatient + n_post, n_patients // 2)
    n_inpatient = min(n_inpatient, n_active)
    active: list[dict[str, str]] = []
    active_patients: set[str] = set()
    for row in shuffled:
        if len(active) >= n_active:
            break
        if row["patient_nbr"] not in active_patients:
            active_patients.add(row["patient_nbr"])
            active.append(row)
    inpatient, post = active[:n_inpatient], active[n_inpatient:]
    pool = [row for row in shuffled if row["patient_nbr"] not in active_patients]
    historical = rng.sample(pool, min(n_historical, len(pool)))
    historical.sort(key=lambda row: int(row["encounter_id"]))
    return historical, inpatient, post


def seed(
    conn: sqlite3.Connection | None = None, *, reset: bool = False, source_csv: Path | str | None = None,
    historical: int | None = None, inpatient: int | None = None, post_discharge: int | None = None,
    pipeline_runs: int = 5, log: Log = print,
) -> dict[str, Any]:
    """Create and populate the database. Idempotent: does nothing when already seeded unless `reset`."""
    own = conn is None
    db = conn or database.connect()
    try:
        database.init_schema(db)
        if database.is_seeded(db) and not reset:
            return {"skipped": True, "reason": "database already seeded"}
        if not ml_adapter.load():
            raise ModelUnavailable("Cannot seed: the model is not trained. Run scripts/train_model.py first.")
        ai_adapter.service()
        path = Path(source_csv) if source_csv else settings.holdout_csv
        if not path.exists():
            raise SeedError(f"Cannot seed: {path} not found. Run scripts/train_model.py first.")
        started = time.monotonic()
        database.reset(db)
        result = _populate(db, path, historical if historical is not None else settings.seed_historical,
                           inpatient if inpatient is not None else settings.seed_inpatient,
                           post_discharge if post_discharge is not None else settings.seed_post_discharge,
                           pipeline_runs, log)
        result["seconds"] = round(time.monotonic() - started, 1)
        db.commit()
        log(f"[seed] done in {result['seconds']} s: {result}")
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        if own:
            db.close()


def _populate(conn: sqlite3.Connection, path: Path, n_historical: int, n_inpatient: int, n_post: int,
              pipeline_runs: int, log: Log) -> dict[str, Any]:
    rng = random.Random(settings.seed_random_state)
    today = util.today()
    now = datetime.now(timezone.utc)

    users.seed_staff(conn)
    for name in codes.DEPARTMENTS:
        conn.execute("INSERT INTO departments (name, beds, baseline_occupancy) VALUES (?,?,?)",
                     (name, codes.DEPARTMENT_BEDS[name], round(0.78 + (zlib.crc32(name.encode()) % 15) / 100.0, 2)))
    staff = users.directory(conn)

    rows = [row for row in _read_rows(path) if _usable(row)]
    hist_rows, in_rows, post_rows = _sample(rows, rng, n_historical, n_inpatient, n_post)
    log(f"[seed] sampled {len(hist_rows)} historical, {len(in_rows)} inpatient, {len(post_rows)} post-discharge "
        f"encounters from {path.name} ({len(rows)} usable rows)")

    # ---- 1. insert patients + encounters --------------------------------------------------------------------
    patient_ids: dict[str, int] = {}
    staged: list[dict[str, Any]] = []
    round_robin: dict[str, int] = {}

    def add(row: Mapping[str, str], cohort: str, status: str, admit: str, expected: str | None,
            discharge: str | None, outcome: str, assign: bool) -> None:
        features = ml_adapter.raw_row_to_features(row)
        department = codes.derive_department(features["medical_specialty"], features["diag_1"])
        nbr = row["patient_nbr"]
        if nbr not in patient_ids:
            person = identity.synthesize(int(nbr), features["gender"], features["age_band"], features["race"])
            patient_ids[nbr] = records.insert_patient(conn, {
                **person, "source_patient_nbr": int(nbr), "gender": features["gender"], "race": features["race"],
                "age_band": features["age_band"], "source": "seed", "created_at": util.iso(_utc(admit, 9)),
            })
        coordinator_id = None
        if assign and rng.random() >= 0.15:
            options = users.DEPARTMENT_COORDINATORS.get(department, (5,))
            index = round_robin.get(department, 0)
            round_robin[department] = index + 1
            coordinator_id = options[index % len(options)]
        encounter_id = records.insert_encounter(
            conn, patient_id=patient_ids[nbr], features=features, cohort=cohort, status=status, department=department,
            admit_date=admit, expected_discharge_date=expected, discharge_date=discharge, outcome=outcome,
            outcome_source="dataset" if outcome != "unknown" else None, coordinator_id=coordinator_id,
            clinician_id=users.DEPARTMENT_CLINICIAN.get(department, 1), source_encounter_id=int(row["encounter_id"]),
            created_at=util.iso(_utc(admit, 9 + rng.random() * 8)),
        )
        staged.append({"id": encounter_id, "patient_id": patient_ids[nbr], "features": features, "cohort": cohort,
                       "status": status, "department": department, "admit": admit, "discharge": discharge})

    span = 365
    for index, row in enumerate(hist_rows):
        discharge = (today - timedelta(days=395 - (index * span) // max(1, len(hist_rows)))).isoformat()
        los = max(1, int(float(row.get("time_in_hospital") or 1)))
        add(row, "historical", "discharged", util.add_days(discharge, -los), discharge, discharge,
            "readmitted_30d" if row.get("readmitted") == "<30" else "not_readmitted", assign=False)
    for row in in_rows:
        los = max(1, int(float(row.get("time_in_hospital") or 1)))
        days_left = rng.choices((0, 1, 2, 3), weights=(3, 4, 2, 1))[0]
        add(row, "active", "inpatient", (today - timedelta(days=max(0, los - days_left))).isoformat(),
            (today + timedelta(days=days_left)).isoformat(), None, "unknown", assign=True)
    for row in post_rows:
        los = max(1, int(float(row.get("time_in_hospital") or 1)))
        discharge = (today - timedelta(days=rng.randint(1, 29))).isoformat()
        add(row, "active", "discharged", util.add_days(discharge, -los), discharge, discharge, "unknown", assign=True)
    log(f"[seed] inserted {len(patient_ids)} patients and {len(staged)} encounters")

    # ---- 2. score everything -----------------------------------------------------------------------------------
    predictions: list[dict[str, Any]] = []
    for start in range(0, len(staged), 2000):
        chunk = staged[start:start + 2000]
        predictions += ml_adapter.predict_batch([item["features"] for item in chunk],
                                                top_k=settings.top_k_drivers, with_drivers=True)
    for item, prediction in zip(staged, predictions):
        item["tier"] = prediction["tier"]
        item["probability"] = prediction["probability"]
        if item["cohort"] == "historical":
            scored_at = util.iso(_utc(item["discharge"], -24 + 8 + rng.random() * 8))
            scoring.persist_assessment(conn, item["id"], prediction, item["features"], "seed", None,
                                       write_audit=False, created_at=scored_at)
        else:
            if item["status"] == "inpatient":
                moment = max(_utc(item["admit"], 10), now - timedelta(hours=2 + rng.random() * 28))
            else:
                moment = _utc(item["discharge"], -24 + 8 + rng.random() * 7)
            item["scored_at"] = _clamp_past(moment)
            with util.frozen_time(item["scored_at"]):
                audit.log(conn, None, "patient.created", "encounter", item["id"],
                          f"Admitted to {item['department']} (seeded from the public dataset)",
                          encounter_id=item["id"], patient_id=item["patient_id"], details={"source": "seed"})
                scoring.persist_assessment(conn, item["id"], prediction, item["features"], "seed", None)
    # Historical encounters are closed: their flags are not part of the review workload.
    conn.execute("UPDATE risk_assessments SET review_status = 'not_required' WHERE encounter_id IN"
                 " (SELECT id FROM encounters WHERE cohort = 'historical')")
    conn.execute("UPDATE encounters SET risk_review_status = 'not_required' WHERE cohort = 'historical'")
    log(f"[seed] scored {len(predictions)} encounters with model {predictions[0]['model_version'] if predictions else '?'}")

    # ---- 3. rules plans for the active cohort ------------------------------------------------------------------------
    active = [item for item in staged if item["cohort"] == "active"]
    for item in active:
        with util.frozen_time(item["scored_at"] + timedelta(seconds=20)):
            item["plan_id"] = plans.generate_rules_plan(conn, None, item["id"])
    log(f"[seed] drafted {len(active)} rules-based plans")

    # ---- 4. demo activity: reviews, tasks, summaries, reminders ---------------------------------------------------------
    stats = _demo_activity(conn, rng, active, staff, now, today)
    log(f"[seed] demo activity: {stats}")

    # ---- 5. agent pipeline for the highest-risk inpatients ------------------------------------------------------------------
    runs = 0
    candidates = sorted((item for item in active if item["status"] == "inpatient"),
                        key=lambda item: -item["probability"])[:max(0, pipeline_runs)]
    for offset, item in enumerate(candidates):
        with util.frozen_time(_clamp_past(now - timedelta(minutes=95 - offset * 17))):
            agent_runs.run_sync(conn, staff[users.DEPARTMENT_CLINICIAN.get(item["department"], 1)], item["id"],
                                language=None, force_offline=True)
        runs += 1
    log(f"[seed] ran the agent pipeline (offline engine) for {runs} inpatients")

    # ---- 6. synthetic intervention records on the historical cohort ---------------------------------------------------------
    records_created = _historical_interventions(conn, rng, [item for item in staged if item["cohort"] == "historical"])
    log(f"[seed] created synthetic intervention records for {records_created} historical encounters")

    database.set_meta(conn, "seeded_at", util.iso(now))
    database.set_meta(conn, "model_version", ml_adapter.model_version())
    database.set_meta(conn, "seed_params", util.dumps({
        "random_state": settings.seed_random_state, "historical": len(hist_rows), "inpatient": len(in_rows),
        "post_discharge": len(post_rows), "source": path.name, "seeding_day": today.isoformat()}))
    return {"patients": len(patient_ids), "encounters": len(staged), "historical": len(hist_rows),
            "inpatient": len(in_rows), "post_discharge": len(post_rows), "agent_runs": runs,
            "historical_intervention_records": records_created, **stats}


# ---- demo activity ------------------------------------------------------------------------------------------------------------

def _review_probability(item: Mapping[str, Any], today: Any) -> float:
    if item["status"] == "inpatient":
        return 0.3
    since = (today - datetime.fromisoformat(item["discharge"]).date()).days
    return 1.0 if since > 5 else 0.75 if since > 2 else 0.4


def _demo_activity(conn: sqlite3.Connection, rng: random.Random, active: list[dict[str, Any]],
                   staff: Mapping[int, Mapping[str, Any]], now: datetime, today: Any) -> dict[str, int]:
    stats = {"reviews": 0, "tasks": 0, "tasks_completed": 0, "tasks_missed": 0, "summaries": 0, "reminders": 0}
    for item in active:
        clinician = staff[users.DEPARTMENT_CLINICIAN.get(item["department"], 1)]
        encounter = records.get_encounter_row(conn, item["id"])
        coordinator = staff.get(encounter["coordinator_id"]) if encounter["coordinator_id"] else None
        high = scoring.review_required(item["tier"])
        if high:
            if rng.random() >= _review_probability(item, today):
                continue
            reviewer = clinician
        else:
            if rng.random() >= (0.5 if item["tier"] == "moderate" else 0.25) or item["status"] == "inpatient":
                continue
            reviewer = coordinator or clinician
        gap_hours = max(0.4, (now - item["scored_at"]).total_seconds() / 3600.0 - 0.2)
        review_at = _clamp_past(item["scored_at"] + timedelta(hours=min(gap_hours, 0.3 + rng.random() * 19)))
        item["review_at"] = review_at
        with util.frozen_time(review_at):
            if high:
                assessment_id = encounter["current_assessment_id"]
                roll = rng.random()
                if roll < 0.85:
                    request: dict[str, Any] = {"decision": "approve", "notes": rng.choice(_APPROVE_NOTES)}
                elif roll < 0.93:
                    request = {"decision": "modify", "notes": "Clinical picture differs from the model's view.",
                               "modifications": {"override_tier": "high" if item["tier"] == "critical" else "critical"}}
                else:
                    request = {"decision": "reject", "notes": rng.choice(_DISMISS_NOTES)}
                reviews.decide(conn, reviewer, {"target_type": "risk_flag", "target_id": assessment_id, **request})
                stats["reviews"] += 1
                if rng.random() < 0.25 and now - review_at < timedelta(days=3):
                    continue                        # flag reviewed, plan still waiting (recent cases only)
        with util.frozen_time(_clamp_past(review_at + timedelta(minutes=3 + rng.random() * 25))):
            roll = rng.random()
            plan = plans.get(conn, item["plan_id"])
            kept = [{"id": intervention["id"], "type": intervention["type"]} for intervention in plan["interventions"]]
            if roll < 0.70 or len(kept) < 2:
                request = {"decision": "approve", "notes": rng.choice(_APPROVE_NOTES)}
            elif roll < 0.93:
                kept.pop(rng.randrange(len(kept)))
                present = {intervention["type"] for intervention in plan["interventions"]}
                extra = [key for key in ("telemonitoring", "pcp_appointment_7d", "medication_review_call",
                                         "followup_call_48h") if key not in present]
                if extra and rng.random() < 0.6:
                    kept.append({"type": extra[0], "priority": "high"})
                request = {"decision": "modify", "notes": rng.choice(_MODIFY_NOTES),
                           "modifications": {"interventions": kept}}
            else:
                request = {"decision": "reject", "notes": rng.choice(_REJECT_PLAN_NOTES)}
            outcome = reviews.decide(conn, reviewer, {"target_type": "plan", "target_id": item["plan_id"], **request})
            stats["reviews"] += 1
            stats["tasks"] += len(outcome["created_task_ids"])
            item["plan_active"] = outcome["new_status"] in plans.ACTIVE_STATUSES

        # Discharge summary for some reviewed patients, in their preferred language.
        if item.get("plan_active") and high and rng.random() < 0.55:
            with util.frozen_time(_clamp_past(review_at + timedelta(minutes=40 + rng.random() * 60))):
                summary = summaries.generate(conn, reviewer, item["id"], None, "simple", force_offline=True)
                stats["summaries"] += 1
                item["summary_id"] = summary["id"]
                item["summary_language"] = summary["language"]
            if rng.random() < 0.6 or now - review_at > timedelta(days=3):      # only recent drafts stay pending
                with util.frozen_time(_clamp_past(review_at + timedelta(hours=2 + rng.random() * 3))):
                    reviews.decide(conn, clinician, {"target_type": "discharge_summary", "target_id": summary["id"],
                                                     "decision": "approve", "notes": None})
                    stats["reviews"] += 1
                    item["summary_approved"] = True

    _work_tasks(conn, rng, staff, now, today, stats)
    _seed_reminders(conn, rng, active, staff, now, stats)
    return stats


def _work_tasks(conn: sqlite3.Connection, rng: random.Random, staff: Mapping[int, Mapping[str, Any]], now: datetime,
                today: Any, stats: dict[str, int]) -> None:
    """Complete, miss or leave overdue the tasks whose due date has passed."""
    today_text = today.isoformat()
    outcomes, weights = zip(*_OUTCOME_WEIGHTS)
    for pass_number in (1, 2):
        tasks = conn.execute(
            "SELECT t.id, t.due_at, t.assigned_to, t.type, e.clinician_id, e.coordinator_id FROM followup_tasks t"
            " JOIN encounters e ON e.id = t.encounter_id WHERE t.status = 'pending' ORDER BY t.due_at, t.id").fetchall()
        for task in tasks:
            due_day = task["due_at"][:10]
            actor = staff.get(task["assigned_to"]) or staff.get(task["coordinator_id"]) or staff[task["clinician_id"] or 1]
            if due_day >= today_text:
                if pass_number == 1 and due_day <= util.add_days(today_text, 1) and rng.random() < 0.12:
                    with util.frozen_time(_clamp_past(now - timedelta(minutes=20 + rng.random() * 200))):
                        followups.update(conn, actor, task["id"], {"status": "in_progress"})
                continue
            age = (today - datetime.fromisoformat(due_day).date()).days
            if pass_number == 2:
                if task["type"] != "custom" or age < 2:
                    continue
                complete, miss = 1.0, 0.0           # escalations older than two days were dealt with
            else:
                complete, miss = (0.80, 0.14) if age > 7 else (0.64, 0.08)
            roll = rng.random()
            done_at = _clamp_past(_utc(due_day, 8 + rng.random() * 8) + timedelta(days=rng.choice((0, 0, 0, 1))))
            with util.frozen_time(done_at):
                if roll < complete:
                    outcome = rng.choices(outcomes, weights=weights)[0] if pass_number == 1 else "reached_issue_resolved"
                    followups.update(conn, actor, task["id"], {
                        "status": "completed", "outcome": outcome, "outcome_notes": rng.choice(_OUTCOME_NOTES[outcome])})
                    stats["tasks_completed"] += 1
                elif roll < complete + miss:
                    followups.update(conn, actor, task["id"], {
                        "status": "missed", "outcome": "no_answer",
                        "outcome_notes": "Three attempts on different days, no answer. Letter sent."})
                    stats["tasks_missed"] += 1
                elif age <= 2 and rng.random() < 0.4:
                    followups.update(conn, actor, task["id"], {"outcome": "no_answer",
                                                               "outcome_notes": "No answer; will try again."})


def _seed_reminders(conn: sqlite3.Connection, rng: random.Random, active: list[dict[str, Any]],
                    staff: Mapping[int, Mapping[str, Any]], now: datetime, stats: dict[str, int]) -> None:
    by_id = {item["id"]: item for item in active}
    tasks = conn.execute(
        "SELECT t.id, t.encounter_id, t.due_at, t.status, t.assigned_to, e.coordinator_id, e.clinician_id"
        " FROM followup_tasks t JOIN encounters e ON e.id = t.encounter_id"
        " WHERE t.channel = 'phone' AND e.status = 'discharged' AND t.status IN ('completed','pending','missed')"
        " ORDER BY t.id").fetchall()
    for task in tasks:
        if stats["reminders"] >= 70 or rng.random() >= 0.3:
            continue
        actor = staff.get(task["coordinator_id"]) or staff.get(task["assigned_to"]) or staff[task["clinician_id"] or 1]
        drafted_at = _clamp_past(_utc(task["due_at"][:10], -24 + 9 + rng.random() * 6))
        channel = rng.choices(("sms", "whatsapp", "email"), weights=(5, 4, 1))[0]
        purpose = "missed_followup" if task["status"] == "missed" else "followup_call_notice"
        with util.frozen_time(drafted_at):
            reminder_id = reminders.generate(conn, actor, {"encounter_id": task["encounter_id"], "channel": channel,
                                                           "purpose": purpose, "task_id": task["id"]})
            stats["reminders"] += 1
        if rng.random() < 0.8:
            with util.frozen_time(_clamp_past(drafted_at + timedelta(minutes=5 + rng.random() * 50))):
                reminders.send(conn, actor, reminder_id)
    # Approved discharge instructions released to some patients in their own language.
    for item in by_id.values():
        if not item.get("summary_approved") or rng.random() >= 0.6:
            continue
        encounter = records.get_encounter_row(conn, item["id"])
        actor = staff.get(encounter["coordinator_id"]) or staff[encounter["clinician_id"] or 1]
        sent_at = _clamp_past(item["review_at"] + timedelta(hours=6 + rng.random() * 4))
        with util.frozen_time(sent_at):
            reminder_id = reminders.generate(conn, actor, {
                "encounter_id": item["id"], "channel": rng.choice(("whatsapp", "email")),
                "purpose": "discharge_instructions", "language": item["summary_language"]})
            reminders.send(conn, actor, reminder_id)
            stats["reminders"] += 1


def _historical_interventions(conn: sqlite3.Connection, rng: random.Random, historical: list[dict[str, Any]]) -> int:
    """Synthetic completed-intervention records for about 55% of high and critical historical
    encounters (feeds the effectiveness report; does not alter the dataset outcomes)."""
    created = 0
    for item in historical:
        if not scoring.review_required(item["tier"]) or rng.random() >= 0.55:
            continue
        context = build_patient_context(item["id"], conn)
        recommended = ai_adapter.recommend_interventions(context)
        chosen = [entry for entry in recommended if entry["type"] in catalog.CATALOG_BY_TYPE and rng.random() < 0.8]
        if not chosen and recommended:
            chosen = [recommended[0]]
        if not chosen:
            continue
        assessment_id = conn.execute("SELECT current_assessment_id FROM encounters WHERE id = ?", (item["id"],)).fetchone()[0]
        clinician_id = users.DEPARTMENT_CLINICIAN.get(item["department"], 1)
        drafted = util.iso(_utc(item["discharge"], -24 + 10))
        reviewed = util.iso(_utc(item["discharge"], -24 + 14))
        cursor = conn.execute(
            "INSERT INTO intervention_plans (encounter_id, assessment_id, version, is_current, source, status, summary,"
            " rationale, goals_json, citations_json, mode, created_at, reviewed_by, reviewed_at, review_notes)"
            " VALUES (?,?,1,1,'rules','approved',?,?,'[]','[]','offline',?,?,?,?)",
            (item["id"], assessment_id, "Synthetic historical intervention record (demo data).",
             "Synthetic record created at seeding to illustrate the effectiveness report.", drafted, clinician_id,
             reviewed, "Synthetic historical record"),
        )
        plan_id = cursor.lastrowid
        for entry in chosen:
            done = util.iso(_utc(item["discharge"], int(entry.get("due_in_days") or 0) * 24 + 12))
            conn.execute(
                "INSERT INTO interventions (plan_id, encounter_id, type, title, description, rationale, priority,"
                " owner_role, due_in_days, due_date, linked_drivers_json, citations_json, source, status, completed_at,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'rules','completed',?,?,?)",
                (plan_id, item["id"], entry["type"], entry["title"], entry.get("description") or "",
                 entry.get("rationale") or "", entry.get("priority") or "routine", entry.get("owner_role") or "coordinator",
                 int(entry.get("due_in_days") or 0), util.add_days(item["discharge"], int(entry.get("due_in_days") or 0)),
                 util.dumps(entry.get("linked_drivers") or []), util.dumps(entry.get("citations") or []),
                 done, drafted, done),
            )
        created += 1
    return created
