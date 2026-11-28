# CareBridge AI: Architecture

AI Hospital Readmission Risk & Care Coordination Assistant. Clinical decision **support** on a de-identified public dataset. Every AI output is a draft until a clinician approves, modifies or rejects it.

Read order for engineers: this file, then `docs/API_CONTRACT.md` (REST), then `docs/INTERNAL_INTERFACES.md` (Python boundaries). Three Python modules are already written and **frozen** (do not edit, import them):

| File | Purpose |
|---|---|
| `backend/app/config.py` | `settings` (paths, env vars, policy constants). The only place that reads the environment. |
| `backend/app/contracts.py` | TypedDicts for every dict that crosses a team boundary (`PatientFeatures`, `RiskPrediction`, `PatientContext`, `AgentStep`, ...). |
| `backend/app/common/codes.py` | Dataset ID maps, ICD-9 grouping and descriptions, `derive_department`, department bed counts. |
| `backend/app/common/catalog.py` | The synthetic intervention catalog (15 intervention types) and `combined_rrr`. |

If one of these is wrong for you, do not fork it: adapt inside your own package and note it in your hand-off summary.

---

## 1. System overview

```
 Browser (React + TS + Vite, :5173 dev / served by FastAPI in demo)
    |  REST JSON + Server-Sent Events, all under /api
    v
 FastAPI app (backend/app/main.py, :8000)
    |-- api/        routers, pydantic request models, error handlers
    |-- services/   business logic: ingestion, scoring, worklist, plans, reviews,
    |               follow-ups, reminders, analytics, capacity, audit, context builder
    |-- db/         SQLite (stdlib sqlite3), schema, connection helper
    |
    |-- ml/         predictor facade over a scikit-learn model trained on UCI Diabetes 130-US
    |               (artifacts: model.joblib + model_card.json)
    |
    |-- ai/         service facade
    |     |-- llm        Anthropic client wrapper, live/offline switch
    |     |-- rag        knowledge_base/*.md -> chunks -> BM25 + TF-IDF hybrid index
    |     |-- agents     orchestrator + 7 specialised agents, step trace
    |     |-- offline    deterministic rule + template engine (same outputs, no LLM)
    |
    `-- common/     frozen shared code tables and catalog
```

Request flow for the flagship feature ("Run care team"):

1. `POST /api/agents/runs {encounter_id}` creates an `agent_runs` row, returns it (`202`), and starts a worker thread.
2. The worker builds a `PatientContext` (services) and calls `app.ai.service.run_care_pipeline(context, on_step=...)`.
3. Each agent emits `step_started` / `step_completed`; the callback persists `agent_steps` rows and pushes the event to an in-memory per-run queue.
4. `GET /api/agents/runs/{id}/stream` (SSE) replays persisted steps, then relays live events until `run_completed`.
5. On completion the backend persists the result as **drafts**: a new intervention plan version, a discharge summary, reminder drafts. Nothing is activated until a clinician reviews it.

Dependency rules (enforced by convention):

- `ml` imports only `app.config`, `app.contracts`, `app.common`.
- `ai` imports only `app.config`, `app.contracts`, `app.common`. It never touches the database or `app.ml`; everything it needs arrives in the `PatientContext`.
- `services` / `api` import `ml.predictor`, `ml.features`, `ai.service` only through the public functions in `docs/INTERNAL_INTERFACES.md`.
- All cross-boundary functions are synchronous. FastAPI endpoints that call the AI layer are plain `def` (thread pool) or use a worker thread.

---

## 2. Directory layout and ownership

```
Hackathon Project/
  README.md                         architect (stub) -> frontend/backend finalise run instructions
  docs/
    ARCHITECTURE.md  API_CONTRACT.md  INTERNAL_INTERFACES.md      architect, frozen
  backend/
    requirements.txt                architect; append only, with a comment naming who added what
    .env.example                    architect
    .venv/                          exists
    data/
      raw/diabetic_data.csv, IDS_mapping.csv      exists, read-only
      processed/holdout.csv         written by ML (train_model.py), read by Backend (seed.py)
      app.db                        written by Backend (seed.py)
    app/
      __init__.py
      config.py                     FROZEN (architect)
      contracts.py                  FROZEN (architect)
      common/codes.py, catalog.py   FROZEN (architect)
      main.py                       BACKEND CORE
      db/**                         BACKEND CORE   (database.py, schema.sql, ...)
      api/**                        BACKEND CORE   (one router module per API_CONTRACT section)
      services/**                   BACKEND CORE   (context.py, scoring.py, worklist.py, plans.py, reviews.py,
                                                    followups.py, reminders.py, summaries.py, agent_runs.py,
                                                    analytics.py, capacity.py, audit.py, ingestion.py)
      ml/**                         ML             (features.py, predictor.py, training.py, explain.py, artifacts/)
      ai/**                         AI             (service.py facade, llm.py, rag/, agents/, offline/, prompts/, i18n/)
    knowledge_base/**               AI             (markdown guideline documents with front-matter)
    scripts/
      train_model.py                ML
      seed.py                       BACKEND CORE
    tests/**                        BACKEND CORE   (ML and AI may add tests only under tests/ml/** and tests/ai/**)
  frontend/**                       FRONTEND       (src/types/api.ts is generated from the contract: do not hand-edit
                                                    type shapes, add UI-only types in other files)
```

Commands (all from `backend/`, using `.venv\Scripts\python.exe`):

| Step | Command | Owner |
|---|---|---|
| Train | `python scripts/train_model.py` writes `app/ml/artifacts/model.joblib`, `model_card.json`, `data/processed/holdout.csv` | ML |
| Seed | `python scripts/seed.py [--reset]` creates `data/app.db` | Backend |
| Run | `python -m uvicorn app.main:app --port 8000` (serves `/api` and `frontend/dist`) | Backend |
| Frontend dev | `npm run dev` in `frontend/` (port 5173, proxies `/api` to 8000) | Frontend |
| Frontend build | `npm run build` in `frontend/` writes `frontend/dist` | Frontend |
| Tests | `python -m pytest tests -q` | Backend |

Startup behaviour of `app.main`:

- If the model artifact is missing, the app still starts; scoring endpoints return `503 model_unavailable`.
- If `data/app.db` is missing or empty and the model is available, the app seeds itself on startup (same code as `scripts/seed.py`) so "one command" works.
- `ml.predictor.load()` and `ai.service.warm_up()` are called once at startup.
- SPA fallback: any non-`/api` path that is not a file in `frontend/dist` returns `index.html`.

---

## 3. Data: what is real and what is synthetic

| Item | Source |
|---|---|
| Clinical features, diagnoses, utilisation, medications, 30-day readmission label | **Real**, UCI Diabetes 130-US Hospitals (1999-2008), de-identified |
| Model, metrics, thresholds, drivers | **Real**, computed by `train_model.py` on that data |
| Patient names, MRN, phone, email, exact age inside the age band, preferred language | **Synthetic**, deterministic from `patient_nbr` |
| Social screening flags (`lives_alone`, `has_caregiver`, `transport_barrier`) | **Synthetic**, not model inputs; they only influence rule-based intervention suggestions |
| Calendar dates | **Synthetic**. The dataset has no dates. See section 4. |
| Staff, department bed counts, intervention catalog, costs, assumed effect sizes | **Synthetic** planning assumptions |
| Seeded follow-up tasks, reminders, reviews | **Synthetic** demo activity created by `seed.py` through the same service functions the API uses |

The UI must show a persistent banner: "Clinical decision support on de-identified public data. Synthetic names and contacts. Clinician review required." Assumptions (effect sizes, costs, beds) are labelled as assumptions wherever they are displayed. No metric is hand-written anywhere.

---

## 4. Cohorts and seeding

`scripts/train_model.py` splits encounters **by patient** (`patient_nbr`) into train / validation / test (70 / 10 / 20) after removing encounters with a death or hospice disposition (`codes.EXCLUDED_DISCHARGE_DISPOSITIONS`). It writes the raw-format rows of the **test** split, including `readmitted`, to `data/processed/holdout.csv`. The application is seeded only from that file, so every score shown in the app is an out-of-sample score.

`scripts/seed.py` builds two cohorts (sizes in `settings`):

| Cohort | Size | Status | Dates (relative to seeding day `T`) | Outcome |
|---|---|---|---|---|
| `historical` | 6000 | `discharged` | Rows sorted by original `encounter_id` (roughly chronological in the source) and spread in that order over discharge dates `T-395` .. `T-31`; `admit_date = discharge_date - time_in_hospital` | Known from the dataset: `readmitted == "<30"` gives `readmitted_30d`, else `not_readmitted` (`outcome_source = "dataset"`) |
| `active` inpatient | 140 | `inpatient` | `admit_date = T - (time_in_hospital - d)`, `expected_discharge_date = T + d`, `d` in 0..3 | `unknown` (the dataset label is **not** stored) |
| `active` post-discharge | 220 | `discharged` | `discharge_date` in `T-29` .. `T-1` | `unknown` |

Sampling is random with `settings.seed_random_state`; the three samples are disjoint by patient. Sorting historical rows by source `encounter_id` preserves the real month-to-month variation of the source data instead of producing a flat line. The dashboard notes that dates are synthetic.

Seeding steps, all through service-layer functions so audit entries exist:

1. Insert staff (`users`: 4 clinicians, 5 coordinators, 2 pharmacists, 2 nurses, 1 social worker, 1 admin) and `departments` (from `codes.DEPARTMENT_BEDS`).
2. For each sampled row: `ml.features.raw_row_to_features(row)`, `codes.derive_department`, synthetic identity, insert `patients` + `encounters`.
3. Batch score everything with `ml.predictor.predict_batch` (`with_drivers=True`); insert `risk_assessments` + `risk_drivers`.
4. Active cohort only: `ai.service.recommend_interventions(context)` creates a rules-based plan (status per section 7), assign coordinators round-robin by department, leave about 15% unassigned.
5. Demo activity on the post-discharge cohort: review about 60% of the pending items as seeded clinicians (mostly approve, some modify, a few reject), which creates follow-up tasks; mark tasks whose due date has passed as completed (about 70%, with outcomes), missed (10%) or leave them pending so they show as overdue (20%); create some sent reminders. About 40% of pending reviews stay pending so the review queue is populated.
6. Run `ai.service.run_care_pipeline(..., force_offline=True)` for the 5 highest-risk inpatients so the agent trace screen has content before the first live run.
7. Historical cohort: synthetic intervention records for about 55% of high and critical encounters (status `completed`, catalog types chosen by the rules engine) to feed the effectiveness report. They do not alter the dataset outcomes.

---

## 5. Departments

A department is derived once at ingestion by `codes.derive_department(medical_specialty, diag_1)` and stored on the encounter:

1. If `medical_specialty` is a specific specialty, it wins (exact table `_SPECIALTY_EXACT` in `codes.py`, for example `Cardiology`, `Surgery-Cardiovascular/Thoracic` -> Cardiology; `Nephrology`, `Urology` -> Nephrology & Urology; `Surgery-General` -> General Surgery).
2. Otherwise (missing `?`, which is 49% of rows, and generalist values such as `InternalMedicine`, `Family/GeneralPractice`, `Emergency/Trauma`, `Hospitalist`, `Pediatrics`, `Radiologist`) the ICD-9 group of the primary diagnosis routes the patient: Circulatory -> Cardiology, Respiratory -> Pulmonology, Diabetes and Endocrine/Metabolic -> Endocrinology, Genitourinary -> Nephrology & Urology, Digestive -> Gastroenterology, Nervous -> Neurology, Musculoskeletal and Injury -> Orthopedics, Neoplasms -> Oncology, Mental -> Psychiatry, Pregnancy -> Obstetrics & Gynecology.
3. Everything else -> Internal Medicine.

ICD-9 grouping is `codes.diagnosis_group` (integer part of the code: 390-459 and 785 Circulatory, 460-519 and 786 Respiratory, 520-579 and 787 Digestive, 250 Diabetes, 800-999 Injury, 710-739 Musculoskeletal, 580-629 and 788 Genitourinary, 140-239 Neoplasms, V and E codes Supplementary, and so on).

Measured on the full raw dataset (101,766 encounters), this produces the following distribution and observed 30-day readmission rates:

| Department | Encounters | 30-day readmission |
|---|---:|---:|
| Cardiology | 30,707 | 11.2% |
| Pulmonology | 13,813 | 9.8% |
| Orthopedics | 10,696 | 11.2% |
| Endocrinology | 10,227 | 12.8% |
| Internal Medicine | 9,706 | 11.4% |
| Gastroenterology | 8,805 | 10.8% |
| Nephrology & Urology | 6,559 | 11.9% |
| General Surgery | 3,363 | 10.6% |
| Oncology | 2,936 | 13.3% |
| Psychiatry | 2,209 | 12.1% |
| Neurology | 1,731 | 8.6% |
| Obstetrics & Gynecology | 1,014 | 5.3% |

For manually created or uploaded patients a `department` may be supplied explicitly; otherwise the same function is used.

---

## 6. Risk model, tiers and thresholds

Target: `readmitted == "<30"` (11.2% of raw encounters). ML chooses the algorithm; the recommended deployed model is a regularised logistic regression on engineered features with probability calibration, because it gives exact additive per-patient contributions. A gradient-boosting model and a "prior admissions only" baseline are trained as benchmarks and reported in the model card.

Outputs per encounter (`contracts.RiskPrediction`): calibrated `probability`, `risk_score = round(100 * probability)`, `percentile` in the validation score distribution, `tier`, and the top 8 `drivers`.

**Tier policy.** Thresholds are probability cut-offs frozen at training time from the validation score distribution and stored in `model_card.json` (`thresholds`):

| Tier | Definition | Share of patients | Review | Default handling |
|---|---|---|---|---|
| `critical` | probability >= 95th percentile of validation scores | top 5% | **Clinician review mandatory** | Full plan, home visit considered, call series |
| `high` | >= 80th percentile | next 15% | **Clinician review mandatory** | Full plan, call within 48 h, medication reconciliation |
| `moderate` | >= 50th percentile | next 30% | Coordinator or clinician may approve | Light-touch plan |
| `low` | below the median | bottom 50% | Not required | Standard discharge |

`tier` is always derived by `ml.predictor.tier_for(probability)`; nobody else hard-codes cut-offs. The model card reports, per tier, the observed readmission rate and lift on the test set, so the UI can state for example "critical tier: observed readmission rate X%, Y times the average" using real numbers.

`effective_tier` = clinician override if the risk flag was overridden or dismissed, otherwise the model tier. Worklist, review rules and analytics use `effective_tier`.

Drivers: signed contributions in log-odds relative to the average patient, aggregated to the closed vocabulary `contracts.DRIVER_FEATURES` (24 keys), each with a label, a display value, a category, a `modifiable` flag and a one-sentence explanation.

**Worklist priority score** (0..100, computed by the backend):

```
priority = min(100, round(0.70 * percentile + urgency + review + overdue + unassigned))
urgency    = 12 if inpatient and expected discharge <= 1 day away
             10 if discharged <= 7 days ago
              5 if discharged 8..14 days ago, else 0
review     =  8 if the risk flag or the current plan is awaiting review
overdue    =  5 per overdue follow-up task, max 10
unassigned =  3 if no coordinator is assigned
```

Each component that fires contributes a string to `priority_reasons`.

---

## 7. Human-in-the-loop state machines

Identity: no login. The frontend sends `X-User-Id` (a seeded staff member chosen in a user switcher). Missing header = user 1 (a clinician). Roles: `clinician`, `coordinator`, `pharmacist`, `nurse`, `social_worker`, `admin`.

Who may review: targets on encounters whose `effective_tier` is `high` or `critical`, and every discharge summary, require role `clinician`. Plans for `low` / `moderate` encounters may also be reviewed by a `coordinator`. Anything else returns `403 forbidden`.

### 7.1 Risk flag (`risk_assessments.review_status`)

```
scoring -> not_required                       (tier low / moderate)
scoring -> pending                            (tier high / critical)
pending --approve--> confirmed                (effective_tier = tier)
pending --modify---> overridden               (modifications.override_tier required; effective_tier = override)
pending --reject---> dismissed                (notes required; effective_tier = modifications.override_tier or "moderate")
confirmed | overridden | dismissed --any decision--> new state (re-review allowed, new reviews row)
not_required --modify--> overridden           (a clinician may escalate a low/moderate patient)
re-score (new assessment row, is_current) --> pending | not_required again
```

### 7.2 Intervention plan (`intervention_plans.status`)

```
generate (rules | agents | manual) -> draft            (effective_tier low / moderate)
                                   -> pending_review   (effective_tier high / critical)
draft | pending_review --approve--> approved
draft | pending_review --modify---> modified      (modifications.interventions = full final list)
draft | pending_review --reject---> rejected      (notes required)
approved | modified | draft | pending_review --newer plan activated or generated--> superseded
```

- A plan is **active** when its status is `approved` or `modified`. Only one plan per encounter has `is_current = 1` (the newest version). The active plan stays in force while a newer version awaits review.
- Activation (approve / modify): every non-rejected intervention moves `proposed -> approved`; for each one, follow-up tasks are created from `catalog.schedule_offsets_days` (due `discharge_date + offset`, or `expected_discharge_date + offset` while inpatient; offset 0 while inpatient is due today); pending tasks of the previously active plan are cancelled; the previous plan becomes `superseded`.
- Rejection: all interventions become `rejected`; no tasks. The reviewer can trigger regeneration.
- Editing interventions directly (`POST/PATCH/DELETE`) is allowed while the plan is `draft` / `pending_review`. On an active plan, adding an intervention creates it as `approved` with its tasks (the act is audited as a clinician/coordinator action); deleting is replaced by cancelling.

Intervention status: `proposed -> approved -> in_progress -> completed`, or `cancelled` / `rejected`. The backend moves an intervention to `in_progress` when one of its tasks starts or completes and to `completed` when all its tasks are `completed`, `missed` or `cancelled` with at least one completed.

### 7.3 Discharge summary (`discharge_summaries.status`)

```
generate -> draft --approve--> approved
                  --modify---> approved   (edited = 1, modifications.sections / medications applied)
                  --reject---> rejected
newer version in the same language -> superseded
```

Only an `approved` summary can be released to the patient: a reminder with purpose `discharge_instructions` requires one in that language (`409 conflict` otherwise). The UI prints / exports only approved summaries and watermarks drafts.

### 7.4 Follow-up task (`followup_tasks.status`)

`pending -> in_progress -> completed | missed | cancelled`; `pending -> completed` directly is allowed. `overdue` is not a status: it is computed (`status in (pending, in_progress)` and `due_at < now`). Completing requires an `outcome`:
`reached_stable`, `reached_issue_resolved`, `escalated_to_clinician`, `no_answer`, `declined`, `readmitted`, `appointment_booked`, `completed_other`. Outcome `readmitted` also records the encounter outcome `readmitted_30d`. Outcome `no_answer` keeps the task `pending`, increments `attempts` and moves `due_at` by one day (max 3 attempts, then `missed`).

### 7.5 Reminder (`reminders.status`)

`draft -> sent` (simulated provider, always audited with the sender), `draft -> scheduled -> sent`, `draft | scheduled -> cancelled`. Sending is a human action; `POST /api/reminders/run-due` only creates **drafts** automatically. Simulated delivery: status `sent`, `delivery_status = "simulated_delivered"`, a fake provider id `SIM-<uuid8>`; nothing leaves the machine.

### 7.6 Audit

Every state change above writes one `audit_log` row (actor, action, entity, encounter, human-readable summary, JSON details with before/after). Action vocabulary: `patient.created`, `patient.csv_imported`, `encounter.updated`, `encounter.assigned`, `encounter.discharged`, `encounter.outcome_recorded`, `risk.scored`, `risk.reviewed`, `plan.generated`, `plan.reviewed`, `intervention.created`, `intervention.updated`, `intervention.deleted`, `task.created`, `task.updated`, `reminder.generated`, `reminder.updated`, `reminder.sent`, `summary.generated`, `summary.edited`, `summary.reviewed`, `agent_run.started`, `agent_run.completed`, `agent_run.failed`. System actions use actor `System` (id `null`, role `system`).

---

## 8. Data model (SQLite)

Conventions: `INTEGER PRIMARY KEY AUTOINCREMENT` ids; timestamps are ISO-8601 UTC text (`2026-11-28T09:30:00Z`); dates are `YYYY-MM-DD` text; booleans are 0/1; `*_json` columns are JSON text. Foreign keys on, WAL mode. Index every foreign key and the filter columns named below.

**users**: `id`, `name`, `role`, `title`, `department` (nullable), `email`, `initials`, `active`.

**departments**: `name` PK, `beds`, `baseline_occupancy` (0..1, synthetic).

**patients**: `id`, `mrn` (unique, `MRN-0000000`), `source_patient_nbr` (nullable), `first_name`, `last_name`, `gender`, `race`, `age`, `age_band`, `preferred_language`, `phone`, `email`, `lives_alone`, `has_caregiver`, `transport_barrier`, `source` (`seed` | `manual` | `csv`), `created_at`.

**encounters**: `id`, `patient_id` FK, `source_encounter_id` (nullable), `cohort` (`historical` | `active`), `status` (`inpatient` | `discharged`), `department`, `admit_date`, `expected_discharge_date`, `discharge_date`, `features_json` (`PatientFeatures`), denormalised filter columns `time_in_hospital`, `number_inpatient`, `number_emergency`, `num_medications`, `diag_1`, `primary_diagnosis` (description), `discharge_disposition_id`; outcome: `outcome` (`unknown` | `readmitted_30d` | `not_readmitted`), `outcome_source` (`dataset` | `manual` | null), `outcome_recorded_at`, `readmitted_at`; assignment: `coordinator_id`, `clinician_id`; current risk (denormalised from the current assessment for fast lists): `risk_probability`, `risk_score`, `risk_percentile`, `risk_tier`, `effective_tier`, `risk_review_status`; `created_at`, `updated_at`. Indexes: `cohort,status`, `effective_tier`, `department`, `discharge_date`, `coordinator_id`.

**risk_assessments**: `id`, `encounter_id` FK, `probability`, `risk_score`, `percentile`, `tier`, `baseline_probability`, `model_version`, `features_json` (snapshot), `is_current`, `trigger` (`seed` | `ingest` | `rescore` | `feature_update`), `review_status` (`not_required` | `pending` | `confirmed` | `overridden` | `dismissed`), `override_tier`, `reviewed_by`, `reviewed_at`, `review_notes`, `created_at`.

**risk_drivers**: `id`, `assessment_id` FK, `rank`, `feature`, `label`, `value`, `contribution`, `contribution_pct`, `direction`, `category`, `modifiable`, `explanation`.

**intervention_plans**: `id`, `encounter_id` FK, `assessment_id` FK, `version`, `is_current`, `source` (`rules` | `agents` | `manual`), `status` (7.2), `summary`, `rationale`, `risk_narrative`, `goals_json`, `citations_json`, `critic_json` (nullable `CriticReport`), `medication_review_json` (nullable), `agent_run_id` (nullable), `mode` (`live` | `offline`), `model`, `created_by`, `created_at`, `reviewed_by`, `reviewed_at`, `review_notes`.

**interventions**: `id`, `plan_id` FK, `encounter_id` FK, `type` (catalog key or `custom`), `title`, `description`, `rationale`, `priority`, `owner_role`, `due_in_days`, `due_date`, `linked_drivers_json`, `citations_json`, `source` (`rules` | `agent` | `clinician`), `status` (7.2), `assigned_to`, `completed_at`, `outcome_notes`, `created_at`, `updated_at`.

**reviews**: `id`, `encounter_id` FK, `target_type` (`risk_flag` | `plan` | `discharge_summary`), `target_id`, `decision` (`approve` | `modify` | `reject`), `notes`, `modifications_json`, `reviewer_id`, `reviewer_name`, `reviewer_role`, `tier_at_review`, `created_at`. Append-only.

**followup_tasks**: `id`, `encounter_id` FK, `patient_id` FK, `intervention_id` (nullable), `type` (catalog key or `custom`), `title`, `description`, `channel`, `owner_role`, `assigned_to`, `due_at`, `status` (7.4), `outcome`, `outcome_notes`, `notes`, `attempts`, `completed_at`, `completed_by`, `created_by`, `created_at`, `updated_at`. Indexes: `status,due_at`, `assigned_to`.

**reminders**: `id`, `encounter_id` FK, `patient_id` FK, `task_id` (nullable), `channel`, `purpose`, `language`, `recipient`, `subject`, `body`, `status` (7.5), `scheduled_for`, `sent_at`, `sent_by`, `delivery_status`, `provider_message_id`, `auto_generated`, `mode`, `model`, `created_by`, `created_at`, `updated_at`.

**discharge_summaries**: `id`, `encounter_id` FK, `language`, `version`, `is_current`, `status` (7.3), `content_json` (`DischargeSummaryDraft`), `plain_text`, `edited`, `mode`, `model`, `translation_method`, `agent_run_id` (nullable), `created_by`, `created_at`, `reviewed_by`, `reviewed_at`, `review_notes`.

**agent_runs**: `id`, `encounter_id` FK, `status` (`queued` | `running` | `completed` | `failed`), `language`, `force_offline`, `mode`, `model`, `started_by`, `started_at`, `completed_at`, `duration_ms`, `plan_id`, `discharge_summary_id`, `reminder_ids_json`, `critic_verdict`, `result_json` (`CarePipelineResult` without `steps`), `llm_calls`, `input_tokens`, `output_tokens`, `error`.

**agent_steps**: `id`, `run_id` FK, `step_index`, `agent`, `agent_name`, `role`, `status`, `input_summary`, `output_summary`, `output_json`, `citations_json`, `tools_json`, `mode`, `model`, `started_at`, `completed_at`, `duration_ms`, `input_tokens`, `output_tokens`, `error`. Unique (`run_id`, `step_index`).

**chat_sessions**: `id` (uuid text), `encounter_id` (nullable), `user_id`, `title`, `created_at`. **chat_messages**: `id`, `session_id` FK, `role`, `content`, `citations_json`, `mode`, `model`, `grounded`, `created_at`.

**audit_log**: `id`, `at`, `actor_id` (nullable), `actor_name`, `actor_role`, `action`, `entity_type`, `entity_id`, `encounter_id` (nullable), `patient_id` (nullable), `summary`, `details_json`. Indexes: `at`, `encounter_id`, `action`.

**app_meta**: `key` PK, `value` (seeded_at, model_version at seeding, seed parameters).

The knowledge base is not stored in SQLite: the AI layer indexes `backend/knowledge_base/*.md` in memory at start-up.

---

## 9. AI layer

**LLM mode.** `live` when `settings.anthropic_api_key` is set and `settings.llm_force_offline` is false; otherwise `offline`. If a live call fails (network, auth, refusal, invalid JSON after one retry), that step falls back to the offline engine and is recorded with `mode = "offline"` and the error in the step; the run continues. Every generated artefact carries the `mode` and `model` it was actually produced with, and the UI shows a badge ("Live LLM: <model>" or "Offline engine") globally and per artefact. Offline output is never labelled as LLM output.

**RAG.** `backend/knowledge_base/*.md`, at least 14 documents, each with YAML-style front-matter (`title`, `category`, `tags`, `source`, `updated`). Chunking by heading, about 120 to 220 words per chunk with the heading path kept as `section`. Index: BM25 (own implementation over scikit-learn's tokenisation is fine) plus TF-IDF cosine (1-2 grams), fused by reciprocal rank fusion, score normalised to 0..1. Every plan, summary, medication finding and chat answer carries `Citation` objects; text refers to them as `[C1]`, `[C2]`. Chat answers with no passage above the retrieval floor say so (`grounded = false`) instead of improvising clinical guidance.

Required knowledge-base documents (file stem = `doc_id`): `transitional-care`, `medication-reconciliation`, `diabetes-discharge`, `insulin-hypoglycemia-safety`, `heart-failure-discharge`, `copd-discharge`, `chronic-kidney-disease`, `fall-risk`, `social-determinants`, `follow-up-call-script`, `home-visit-criteria`, `teach-back-health-literacy`, `high-utilizer-care-management`, `readmission-risk-model-guide`, `reminder-messaging-policy`, `polypharmacy-older-adults`.

**Agents** (keys fixed in `contracts.AGENT_ORDER`; the trace always contains these steps in this order):

| # | Key | Role | Tools |
|---|---|---|---|
| 0 | `orchestrator` | Reads the context, decides the plan of work, later assembles the result | `patient_context` |
| 1 | `risk_analyst` | Turns the score and drivers into a clinician-facing risk narrative; separates modifiable from fixed drivers | `risk_drivers` |
| 2 | `evidence_retriever` | Builds queries from drivers, diagnoses and flags; retrieves and ranks guideline passages | `kb_search` |
| 3 | `intervention_planner` | Maps drivers and evidence to catalog interventions with rationale, priority, owner and timing | `catalog_lookup`, `kb_search` |
| 4 | `medication_safety` | Checks the regimen (insulin changes, sulfonylurea in older adults, polypharmacy, metformin with kidney disease...) | `med_rules`, `kb_search` |
| 5 | `discharge_writer` | Plain-language discharge summary and instructions in the requested language | `kb_search`, `phrasebook` |
| 6 | `followup_coordinator` | Follow-up schedule and reminder message drafts | `catalog_lookup`, `reminder_templates` |
| 7 | `safety_critic` | Checks the whole draft before it reaches the clinician: every high-impact driver addressed, every recommendation cited, no dosing instructions, no contradiction with medications, reading level, review disclaimer present. Can request one planner revision. | `checklist` |

Each agent has its own system prompt, receives only the inputs it needs, and returns structured JSON. In offline mode each agent is a deterministic function producing the same structure from rules, templates and the retrieved passages. The critic's hard checks are deterministic code in both modes.

**Languages.** `en`, `hi`, `mr`, `ta`, `te`, `bn`, `es`. Live mode translates with the LLM. Offline mode composes summaries and reminders from a pre-translated phrasebook written by the AI engineer (`translation_method = "template_phrasebook"`); drug names stay in Latin script.

---

## 10. Frontend screens

Shell: left navigation, top bar with global search, user switcher (sets `X-User-Id`), LLM mode badge, model version, and the decision-support banner. All data through TanStack Query against `/api`.

| Route | Screen | Main API |
|---|---|---|
| `/` | **Command centre**: KPIs, readmission trend by department, risk distribution, top drivers, review and follow-up counters | `/dashboard/*`, `/reviews/stats`, `/followups/summary` |
| `/worklist` | **Prioritised worklist**: filters (tier, department, stage, coordinator, review state), priority reasons, suggested interventions, bulk assign, CSV export | `/worklist`, `/worklist/assign` |
| `/patients` | Patient directory with search, filters, cohort switch | `/patients` |
| `/encounters/:id` | **Patient 360**, tabs: Overview (risk gauge, drivers waterfall, diagnoses, medications), What-if simulator, Care plan, Agent run (live trace), Discharge summary (language switch, edit, print), Follow-ups and reminders, Timeline | `/encounters/{id}`, `/risk/what-if`, `/plans`, `/agents/runs`, `/discharge-summary`, `/followups`, `/reminders`, `/encounters/{id}/timeline` |
| `/review` | **Clinician review queue**: risk flag + plan + summary side by side, approve / modify / reject with notes, critic findings, citations | `/reviews/queue`, `/reviews` |
| `/followups` | **Follow-up tracker**: board or table by status, overdue, outcomes, reassign | `/followups` |
| `/reminders` | Reminder centre: drafts, generate, edit, simulated send, delivery log, "generate due reminders" | `/reminders`, `/reminders/run-due` |
| `/ingest` | Patient intake: manual form (driven by `/system/reference` feature schema) and CSV upload with template download and per-row results | `/patients`, `/patients/upload` |
| `/assistant` | **Care assistant chat** with citations, optional patient scope, suggested questions | `/chat` |
| `/knowledge` | Knowledge base browser and hybrid search with score breakdown | `/kb/*` |
| `/agents` | Agent roster and run history, open any run trace | `/agents`, `/agents/runs` |
| `/model` | **Model card**: metrics, ROC, PR, calibration, confusion at thresholds, tier lift, global importance, fairness slices, benchmarks, limitations | `/model/card` |
| `/capacity` | **Bed capacity**: estimate and what-if simulator with sliders, sensitivity curve, by department | `/capacity/*` |
| `/audit` | Audit log with filters | `/audit` |
| `/settings` | System status: LLM mode and reason, model, knowledge-base stats, data provenance | `/system/status` |

---

## 11. Non-functional notes

- Windows 11, Python 3.14, Node 24. No extra services. SQLite file DB, one process.
- SQLite access: one connection per request (`check_same_thread=False` not needed), short transactions, WAL. Worker threads open their own connection.
- SSE: `text/event-stream`, heartbeat comment every 15 s, events described in the API contract. The Vite proxy must not buffer (`/api` proxy with default settings works).
- Errors: one JSON envelope everywhere (API contract section 1).
- No secrets in the repo: `backend/.env` is local only; `.env.example` documents the variables.
