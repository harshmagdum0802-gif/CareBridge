-- CareBridge AI SQLite schema (docs/ARCHITECTURE.md section 8).
-- Timestamps: ISO-8601 UTC text. Dates: YYYY-MM-DD text. Booleans: 0/1. *_json: JSON text.

CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    role        TEXT NOT NULL,
    title       TEXT NOT NULL,
    department  TEXT,
    email       TEXT NOT NULL,
    initials    TEXT NOT NULL,
    active      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS departments (
    name                TEXT PRIMARY KEY,
    beds                INTEGER NOT NULL,
    baseline_occupancy  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS patients (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    mrn                 TEXT NOT NULL UNIQUE,
    source_patient_nbr  INTEGER,
    first_name          TEXT NOT NULL,
    last_name           TEXT NOT NULL,
    gender              TEXT NOT NULL,
    race                TEXT NOT NULL,
    age                 INTEGER NOT NULL,
    age_band            TEXT NOT NULL,
    preferred_language  TEXT NOT NULL DEFAULT 'en',
    phone               TEXT NOT NULL,
    email               TEXT NOT NULL,
    lives_alone         INTEGER NOT NULL DEFAULT 0,
    has_caregiver       INTEGER NOT NULL DEFAULT 1,
    transport_barrier   INTEGER NOT NULL DEFAULT 0,
    source              TEXT NOT NULL DEFAULT 'seed',
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_patients_name ON patients(last_name, first_name);
CREATE INDEX IF NOT EXISTS ix_patients_nbr ON patients(source_patient_nbr);

CREATE TABLE IF NOT EXISTS encounters (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id                INTEGER NOT NULL REFERENCES patients(id),
    source_encounter_id       INTEGER,
    cohort                    TEXT NOT NULL,
    status                    TEXT NOT NULL,
    department                TEXT NOT NULL,
    admit_date                TEXT NOT NULL,
    expected_discharge_date   TEXT,
    discharge_date            TEXT,
    features_json             TEXT NOT NULL,
    time_in_hospital          INTEGER NOT NULL,
    number_inpatient          INTEGER NOT NULL,
    number_emergency          INTEGER NOT NULL,
    num_medications           INTEGER NOT NULL,
    diag_1                    TEXT,
    primary_diagnosis         TEXT NOT NULL,
    discharge_disposition_id  INTEGER NOT NULL,
    outcome                   TEXT NOT NULL DEFAULT 'unknown',
    outcome_source            TEXT,
    outcome_recorded_at       TEXT,
    readmitted_at             TEXT,
    coordinator_id            INTEGER REFERENCES users(id),
    clinician_id              INTEGER REFERENCES users(id),
    current_assessment_id     INTEGER,
    risk_probability          REAL,
    risk_score                INTEGER,
    risk_percentile           REAL,
    risk_tier                 TEXT,
    effective_tier            TEXT,
    risk_review_status        TEXT,
    -- 1 for the most recent encounter of the patient (the "current encounter").
    is_latest                 INTEGER NOT NULL DEFAULT 1,
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_enc_patient ON encounters(patient_id);
CREATE INDEX IF NOT EXISTS ix_enc_cohort_status ON encounters(cohort, status);
CREATE INDEX IF NOT EXISTS ix_enc_tier ON encounters(effective_tier);
CREATE INDEX IF NOT EXISTS ix_enc_department ON encounters(department);
CREATE INDEX IF NOT EXISTS ix_enc_discharge ON encounters(discharge_date);
CREATE INDEX IF NOT EXISTS ix_enc_coordinator ON encounters(coordinator_id);
CREATE INDEX IF NOT EXISTS ix_enc_clinician ON encounters(clinician_id);

CREATE TABLE IF NOT EXISTS risk_assessments (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id          INTEGER NOT NULL REFERENCES encounters(id),
    probability           REAL NOT NULL,
    risk_score            INTEGER NOT NULL,
    percentile            REAL NOT NULL,
    tier                  TEXT NOT NULL,
    baseline_probability  REAL NOT NULL,
    model_version         TEXT NOT NULL,
    features_json         TEXT NOT NULL,
    is_current            INTEGER NOT NULL DEFAULT 1,
    trigger               TEXT NOT NULL,
    review_status         TEXT NOT NULL,
    override_tier         TEXT,
    reviewed_by           INTEGER REFERENCES users(id),
    reviewed_at           TEXT,
    review_notes          TEXT,
    created_at            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ra_encounter ON risk_assessments(encounter_id, is_current);
CREATE INDEX IF NOT EXISTS ix_ra_review ON risk_assessments(review_status, is_current);

CREATE TABLE IF NOT EXISTS risk_drivers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    assessment_id     INTEGER NOT NULL REFERENCES risk_assessments(id),
    rank              INTEGER NOT NULL,
    feature           TEXT NOT NULL,
    label             TEXT NOT NULL,
    value             TEXT NOT NULL,
    contribution      REAL NOT NULL,
    contribution_pct  REAL NOT NULL,
    direction         TEXT NOT NULL,
    category          TEXT NOT NULL,
    modifiable        INTEGER NOT NULL,
    explanation       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rd_assessment ON risk_drivers(assessment_id, rank);
CREATE INDEX IF NOT EXISTS ix_rd_feature ON risk_drivers(feature);

CREATE TABLE IF NOT EXISTS intervention_plans (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id            INTEGER NOT NULL REFERENCES encounters(id),
    assessment_id           INTEGER NOT NULL REFERENCES risk_assessments(id),
    version                 INTEGER NOT NULL,
    is_current              INTEGER NOT NULL DEFAULT 1,
    source                  TEXT NOT NULL,
    status                  TEXT NOT NULL,
    summary                 TEXT NOT NULL DEFAULT '',
    rationale               TEXT NOT NULL DEFAULT '',
    risk_narrative          TEXT,
    goals_json              TEXT NOT NULL DEFAULT '[]',
    citations_json          TEXT NOT NULL DEFAULT '[]',
    critic_json             TEXT,
    medication_review_json  TEXT,
    agent_run_id            INTEGER,
    mode                    TEXT NOT NULL DEFAULT 'offline',
    model                   TEXT,
    created_by              INTEGER REFERENCES users(id),
    created_at              TEXT NOT NULL,
    reviewed_by             INTEGER REFERENCES users(id),
    reviewed_at             TEXT,
    review_notes            TEXT
);
CREATE INDEX IF NOT EXISTS ix_plan_encounter ON intervention_plans(encounter_id, is_current);
CREATE INDEX IF NOT EXISTS ix_plan_status ON intervention_plans(status);
CREATE INDEX IF NOT EXISTS ix_plan_assessment ON intervention_plans(assessment_id);

CREATE TABLE IF NOT EXISTS interventions (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id              INTEGER NOT NULL REFERENCES intervention_plans(id),
    encounter_id         INTEGER NOT NULL REFERENCES encounters(id),
    type                 TEXT NOT NULL,
    title                TEXT NOT NULL,
    description          TEXT NOT NULL DEFAULT '',
    rationale            TEXT NOT NULL DEFAULT '',
    priority             TEXT NOT NULL DEFAULT 'routine',
    owner_role           TEXT NOT NULL DEFAULT 'coordinator',
    due_in_days          INTEGER NOT NULL DEFAULT 0,
    due_date             TEXT,
    linked_drivers_json  TEXT NOT NULL DEFAULT '[]',
    citations_json       TEXT NOT NULL DEFAULT '[]',
    source               TEXT NOT NULL DEFAULT 'rules',
    status               TEXT NOT NULL DEFAULT 'proposed',
    assigned_to          INTEGER REFERENCES users(id),
    completed_at         TEXT,
    outcome_notes        TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_int_plan ON interventions(plan_id);
CREATE INDEX IF NOT EXISTS ix_int_encounter ON interventions(encounter_id);
CREATE INDEX IF NOT EXISTS ix_int_status ON interventions(status);
CREATE INDEX IF NOT EXISTS ix_int_type ON interventions(type);

CREATE TABLE IF NOT EXISTS reviews (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id        INTEGER NOT NULL REFERENCES encounters(id),
    target_type         TEXT NOT NULL,
    target_id           INTEGER NOT NULL,
    decision            TEXT NOT NULL,
    notes               TEXT,
    modifications_json  TEXT,
    reviewer_id         INTEGER NOT NULL REFERENCES users(id),
    reviewer_name       TEXT NOT NULL,
    reviewer_role       TEXT NOT NULL,
    tier_at_review      TEXT NOT NULL,
    -- When the reviewed target was created: lets turnaround be computed with SQL.
    target_created_at   TEXT,
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rev_encounter ON reviews(encounter_id);
CREATE INDEX IF NOT EXISTS ix_rev_created ON reviews(created_at);
CREATE INDEX IF NOT EXISTS ix_rev_reviewer ON reviews(reviewer_id);

CREATE TABLE IF NOT EXISTS followup_tasks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id     INTEGER NOT NULL REFERENCES encounters(id),
    patient_id       INTEGER NOT NULL REFERENCES patients(id),
    intervention_id  INTEGER REFERENCES interventions(id),
    type             TEXT NOT NULL DEFAULT 'custom',
    title            TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    channel          TEXT NOT NULL DEFAULT 'phone',
    owner_role       TEXT NOT NULL DEFAULT 'coordinator',
    assigned_to      INTEGER REFERENCES users(id),
    due_at           TEXT NOT NULL,
    -- Days after discharge this task was scheduled for (null for ad-hoc tasks).
    offset_days      INTEGER,
    status           TEXT NOT NULL DEFAULT 'pending',
    outcome          TEXT,
    outcome_notes    TEXT,
    notes            TEXT,
    attempts         INTEGER NOT NULL DEFAULT 0,
    completed_at     TEXT,
    completed_by     INTEGER REFERENCES users(id),
    created_by       INTEGER REFERENCES users(id),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_task_status_due ON followup_tasks(status, due_at);
CREATE INDEX IF NOT EXISTS ix_task_assigned ON followup_tasks(assigned_to);
CREATE INDEX IF NOT EXISTS ix_task_encounter ON followup_tasks(encounter_id);
CREATE INDEX IF NOT EXISTS ix_task_patient ON followup_tasks(patient_id);
CREATE INDEX IF NOT EXISTS ix_task_intervention ON followup_tasks(intervention_id);

CREATE TABLE IF NOT EXISTS reminders (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id         INTEGER NOT NULL REFERENCES encounters(id),
    patient_id           INTEGER NOT NULL REFERENCES patients(id),
    task_id              INTEGER REFERENCES followup_tasks(id),
    channel              TEXT NOT NULL,
    purpose              TEXT NOT NULL,
    language             TEXT NOT NULL,
    recipient            TEXT NOT NULL,
    subject              TEXT,
    body                 TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'draft',
    scheduled_for        TEXT,
    sent_at              TEXT,
    sent_by              INTEGER REFERENCES users(id),
    delivery_status      TEXT,
    provider_message_id  TEXT,
    auto_generated       INTEGER NOT NULL DEFAULT 0,
    mode                 TEXT NOT NULL DEFAULT 'offline',
    model                TEXT,
    created_by           INTEGER REFERENCES users(id),
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rem_encounter ON reminders(encounter_id);
CREATE INDEX IF NOT EXISTS ix_rem_patient ON reminders(patient_id);
CREATE INDEX IF NOT EXISTS ix_rem_task ON reminders(task_id);
CREATE INDEX IF NOT EXISTS ix_rem_status ON reminders(status);

CREATE TABLE IF NOT EXISTS discharge_summaries (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id        INTEGER NOT NULL REFERENCES encounters(id),
    language            TEXT NOT NULL,
    version             INTEGER NOT NULL,
    is_current          INTEGER NOT NULL DEFAULT 1,
    status              TEXT NOT NULL DEFAULT 'draft',
    content_json        TEXT NOT NULL,
    plain_text          TEXT NOT NULL,
    edited              INTEGER NOT NULL DEFAULT 0,
    mode                TEXT NOT NULL DEFAULT 'offline',
    model               TEXT,
    translation_method  TEXT NOT NULL DEFAULT 'none',
    agent_run_id        INTEGER,
    created_by          INTEGER REFERENCES users(id),
    created_at          TEXT NOT NULL,
    reviewed_by         INTEGER REFERENCES users(id),
    reviewed_at         TEXT,
    review_notes        TEXT
);
CREATE INDEX IF NOT EXISTS ix_sum_encounter ON discharge_summaries(encounter_id, language, is_current);
CREATE INDEX IF NOT EXISTS ix_sum_status ON discharge_summaries(status, is_current);

CREATE TABLE IF NOT EXISTS agent_runs (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id          INTEGER NOT NULL REFERENCES encounters(id),
    status                TEXT NOT NULL DEFAULT 'queued',
    language              TEXT NOT NULL DEFAULT 'en',
    force_offline         INTEGER NOT NULL DEFAULT 0,
    mode                  TEXT NOT NULL DEFAULT 'offline',
    model                 TEXT,
    started_by            INTEGER REFERENCES users(id),
    started_at            TEXT NOT NULL,
    completed_at          TEXT,
    duration_ms           INTEGER,
    plan_id               INTEGER,
    discharge_summary_id  INTEGER,
    reminder_ids_json     TEXT NOT NULL DEFAULT '[]',
    critic_verdict        TEXT,
    result_json           TEXT,
    llm_calls             INTEGER NOT NULL DEFAULT 0,
    input_tokens          INTEGER NOT NULL DEFAULT 0,
    output_tokens         INTEGER NOT NULL DEFAULT 0,
    error                 TEXT
);
CREATE INDEX IF NOT EXISTS ix_run_encounter ON agent_runs(encounter_id);
CREATE INDEX IF NOT EXISTS ix_run_status ON agent_runs(status);

CREATE TABLE IF NOT EXISTS agent_steps (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          INTEGER NOT NULL REFERENCES agent_runs(id),
    step_index      INTEGER NOT NULL,
    agent           TEXT NOT NULL,
    agent_name      TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL,
    input_summary   TEXT NOT NULL DEFAULT '',
    output_summary  TEXT NOT NULL DEFAULT '',
    output_json     TEXT,
    citations_json  TEXT NOT NULL DEFAULT '[]',
    tools_json      TEXT NOT NULL DEFAULT '[]',
    mode            TEXT NOT NULL DEFAULT 'offline',
    model           TEXT,
    started_at      TEXT NOT NULL,
    completed_at    TEXT,
    duration_ms     INTEGER,
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    error           TEXT,
    UNIQUE (run_id, step_index)
);

CREATE TABLE IF NOT EXISTS chat_sessions (
    id            TEXT PRIMARY KEY,
    encounter_id  INTEGER REFERENCES encounters(id),
    user_id       INTEGER REFERENCES users(id),
    title         TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL REFERENCES chat_sessions(id),
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    citations_json  TEXT NOT NULL DEFAULT '[]',
    mode            TEXT,
    model           TEXT,
    grounded        INTEGER,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_chat_session ON chat_messages(session_id);

CREATE TABLE IF NOT EXISTS audit_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,
    actor_id      INTEGER,
    actor_name    TEXT NOT NULL,
    actor_role    TEXT NOT NULL,
    action        TEXT NOT NULL,
    entity_type   TEXT NOT NULL,
    entity_id     INTEGER,
    encounter_id  INTEGER,
    patient_id    INTEGER,
    summary       TEXT NOT NULL,
    details_json  TEXT
);
CREATE INDEX IF NOT EXISTS ix_audit_at ON audit_log(at);
CREATE INDEX IF NOT EXISTS ix_audit_encounter ON audit_log(encounter_id);
CREATE INDEX IF NOT EXISTS ix_audit_action ON audit_log(action);
CREATE INDEX IF NOT EXISTS ix_audit_patient ON audit_log(patient_id);

CREATE TABLE IF NOT EXISTS app_meta (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
