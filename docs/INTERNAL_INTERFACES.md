# CareBridge AI: internal Python interfaces

The functions below are the **only** calls allowed across team boundaries. Code against them before the other side exists. All dict shapes are TypedDicts in `backend/app/contracts.py` (frozen; full listing in the appendix of this file). Import them:

```python
from app.contracts import PatientFeatures, RiskPrediction, PatientContext, CarePipelineResult  # etc.
from app.config import settings
from app.common import codes, catalog
```

General rules:

- Everything is **synchronous**, thread-safe after start-up, and returns plain JSON-serialisable Python (no numpy scalars, no pandas, no datetime objects; timestamps are ISO-8601 UTC strings such as `2026-11-28T09:30:00Z`).
- Functions never return `None` where a dict is declared. They raise the documented exceptions instead.
- `import app.ml.predictor` and `import app.ai.service` must succeed even when the model artifact or API key is missing, and must be cheap (no training, no network at import time).
- Run Python from `backend/` so that `app` is importable: `.venv\Scripts\python.exe -m ...`.

Contents: 1. ML -> Backend/AI, 2. AI -> Backend, 3. Backend -> AI (patient context), 4. Mapping to the REST API, 5. LLM implementation notes, Appendix: `contracts.py`.

---

## 1. ML (owner: ML engineer)

### 1.1 `backend/scripts/train_model.py`

`python scripts/train_model.py` (no arguments needed; `--quick` may subsample for a fast smoke run). It must:

1. Read `settings.raw_data_csv` (read with `keep_default_na=False` or handle that pandas turns the literal string `None` in `max_glu_serum` / `A1Cresult` into NaN).
2. Drop encounters whose `discharge_disposition_id` is in `codes.EXCLUDED_DISCHARGE_DISPOSITIONS`. Target = `readmitted == "<30"`.
3. Split **by `patient_nbr`** into train / validation / test = 70 / 10 / 20 with `random_state=42`.
4. Train the deployed model and the benchmarks, calibrate on validation, compute tier thresholds from validation score percentiles (50th, 80th, 95th; ARCHITECTURE section 6), evaluate everything on test.
5. Write `settings.model_path` (joblib), `settings.model_card_path` (JSON, exactly `contracts.ModelCard`) and `settings.holdout_csv`: the **test-split rows in raw dataset format**, all 50 original columns, unchanged values, `index=False`. Seeding reads this file.
6. Print the headline metrics. Finish in a few minutes on a laptop.

All metrics in the model card are computed, never typed in.

### 1.2 `backend/app/ml/features.py`

```python
from typing import Any, Mapping
from app.contracts import PatientFeatures, FeatureSpec

class FeatureValidationError(ValueError):
    """Raised by normalize_features. `.errors` maps feature key -> message."""
    errors: dict[str, str]

FEATURE_DEFAULTS: PatientFeatures
# Defaults used for missing keys: race "Unknown", gender "Unknown", age_band "[60-70)",
# admission_type_id 1, discharge_disposition_id 1, admission_source_id 7, time_in_hospital 3,
# payer_code "Unknown", medical_specialty "Unknown", num_lab_procedures 43, num_procedures 1,
# num_medications 15, number_outpatient 0, number_emergency 0, number_inpatient 0,
# diag_1 None, diag_2 None, diag_3 None, number_diagnoses 7, max_glu_serum "NotMeasured",
# a1c_result "NotMeasured", medications {}, med_change False, diabetes_med False

def raw_row_to_features(row: Mapping[str, Any]) -> PatientFeatures:
    """Convert one row with RAW DATASET column names (as in diabetic_data.csv / holdout.csv /
    an uploaded CSV, values possibly all strings) into canonical features.
    Handles: "?" -> "Unknown"/None, `age` band string or plain number, `A1Cresult` -> a1c_result,
    "None"/NaN/"" lab values -> "NotMeasured", the 23 drug columns -> `medications` (non-"No" only),
    `change` "Ch" -> med_change True, `diabetesMed` "Yes" -> diabetes_med True, numeric strings -> int.
    Missing columns take FEATURE_DEFAULTS. Ends by calling normalize_features."""

def normalize_features(partial: Mapping[str, Any]) -> PatientFeatures:
    """Fill defaults, coerce types, clamp numeric ranges (time_in_hospital 1..14, ...), validate
    categories and medication names/statuses. Unknown keys are ignored. Returns a NEW complete dict.
    Raises FeatureValidationError for values that cannot be coerced (e.g. age_band "abc")."""

def feature_schema() -> list[FeatureSpec]:
    """One FeatureSpec per PatientFeatures key, in form order, with labels, ranges and choices
    (choices built from app.common.codes). `what_if_editable` is True for: time_in_hospital,
    num_medications, num_lab_procedures, num_procedures, number_inpatient, number_emergency,
    number_outpatient, number_diagnoses, discharge_disposition_id, a1c_result, max_glu_serum,
    medications, med_change, diabetes_med."""
```

Example:

```python
raw_row_to_features({"race": "Caucasian", "gender": "Female", "age": "[70-80)", "admission_type_id": "1",
                     "discharge_disposition_id": "1", "admission_source_id": "7", "time_in_hospital": "7",
                     "payer_code": "MC", "medical_specialty": "?", "num_lab_procedures": "58",
                     "num_procedures": "1", "num_medications": "21", "number_outpatient": "0",
                     "number_emergency": "2", "number_inpatient": "3", "diag_1": "428", "diag_2": "250.02",
                     "diag_3": "585", "number_diagnoses": "9", "max_glu_serum": "None", "A1Cresult": ">8",
                     "metformin": "Steady", "insulin": "Up", "change": "Ch", "diabetesMed": "Yes"})
# -> contracts.EXAMPLE_FEATURES except medical_specialty == "Unknown"
```

### 1.3 `backend/app/ml/predictor.py`

```python
from typing import Any, Mapping
from app.contracts import (PatientFeatures, RiskPrediction, WhatIfResult, ModelCard,
                           TierThresholds, RiskTier)

class ModelNotTrainedError(RuntimeError):
    """Model artifact or model card missing. Backend maps it to HTTP 503 model_unavailable."""

def load(force: bool = False) -> None:
    """Load model.joblib + model_card.json into module state. Idempotent and thread-safe.
    Raises ModelNotTrainedError if the artifacts do not exist."""

def is_loaded() -> bool: ...
def is_available() -> bool:
    """True if the artifacts exist on disk (does not load them)."""

def predict(features: Mapping[str, Any], top_k: int = 8) -> RiskPrediction:
    """Score one encounter. `features` may be partial: it is passed through normalize_features.
    Loads lazily. Target latency: < 20 ms."""

def predict_batch(features_list: list[Mapping[str, Any]], top_k: int = 8,
                  with_drivers: bool = True) -> list[RiskPrediction]:
    """Vectorised scoring, same order as the input. 6,500 rows with drivers in < 20 s.
    with_drivers=False returns drivers == []."""

def what_if(features: Mapping[str, Any], overrides: Mapping[str, Any], top_k: int = 8) -> WhatIfResult:
    """Baseline = features; scenario = {**features, **overrides} (a `medications` override replaces
    the whole map). `changes` lists only keys whose normalised value differs."""

def tier_for(probability: float) -> RiskTier:
    """The single place where probability -> tier is decided (thresholds from the model card)."""

def get_thresholds() -> TierThresholds: ...
def get_model_card() -> ModelCard:
    """Parsed model_card.json (cached)."""
def model_version() -> str: ...
def percentile_for(probability: float) -> float:
    """Percentile (0..100) of a probability within the validation score distribution."""
```

Example return of `predict(contracts.EXAMPLE_FEATURES)` (numbers illustrative):

```python
{
  "probability": 0.4127, "risk_score": 41, "percentile": 98.7, "tier": "critical",
  "baseline_probability": 0.1123, "model_version": "readmit-lr-2026.11.28",
  "drivers": [
    {"rank": 1, "feature": "number_inpatient", "label": "Prior inpatient admissions",
     "value": "3 in the past year", "contribution": 0.92, "contribution_pct": 38.5,
     "direction": "increases", "category": "utilization", "modifiable": False,
     "explanation": "Three hospital admissions in the past year is the strongest signal of another readmission."},
    {"rank": 2, "feature": "primary_diagnosis", "label": "Primary diagnosis",
     "value": "Heart failure (428)", "contribution": 0.31, "contribution_pct": 13.0,
     "direction": "increases", "category": "clinical", "modifiable": False,
     "explanation": "Patients admitted for heart failure return to hospital more often than average."},
    {"rank": 3, "feature": "insulin", "label": "Insulin", "value": "Dose increased",
     "contribution": 0.18, "contribution_pct": 7.5, "direction": "increases",
     "category": "medication", "modifiable": True,
     "explanation": "An insulin dose change during the stay signals unstable glucose control at discharge."}
  ]
}
```

Driver rules (binding):

- `feature` is a key of `contracts.DRIVER_FEATURES`; `category` is that dict's value; `modifiable` is membership in `contracts.MODIFIABLE_DRIVER_FEATURES`. One-hot columns and engineered features are **summed into their parent key** (for example every `diag_1` derived column into `primary_diagnosis`, all non-insulin drug columns and counts into `oral_diabetes_meds`).
- `contribution` is signed log-odds relative to the average (training-mean) patient, so the contributions plus the baseline log-odds reproduce the uncalibrated score for an additive model. If the deployed model is not additive, use a faithful approximation and say so in `ModelCard.explanation_method`.
- `contribution_pct` = `100 * |contribution| / sum(|contribution|)` over all 24 feature keys (so the top-k do not sum to 100).
- `drivers` holds the `top_k` largest by absolute contribution, `rank` 1..k, both directions included. Omit features whose absolute contribution is below 0.005.
- `value` and `explanation` are finished display strings written for a clinician; `explanation` is one sentence, no numbers the model did not produce, and its wording matches `direction`.

`ModelCard` field notes: `tiers[*].observed_rate` and `lift` are measured on the test set; `fairness` covers gender, race, age group (`<45`, `45-64`, `65-74`, `75+`) and payer (Medicare, Medicaid, Private/other, Self-pay/uninsured, Unknown); `confusion` has three rows (moderate, high, critical thresholds); `benchmarks` has at least the deployed model, a gradient-boosting model and a `number_inpatient`-only baseline; `limitations` must mention: 1999-2008 US data, diabetic inpatients only, no vitals / social data, modest discrimination typical of this dataset, synthetic dates in the app.

---

## 2. AI (owner: AI engineer): `backend/app/ai/service.py`

The facade. The backend imports nothing else from `app.ai`. The AI layer never imports `app.db`, `app.services`, `app.api` or `app.ml`.

```python
from typing import Any
from app.contracts import (
    PatientContext, LlmStatus, KbDocument, KbDocumentDetail, KbSearchResponse, KbStats,
    RecommendedIntervention, CarePipelineResult, StepCallback, DischargeSummaryDraft,
    ReminderDraft, ChatTurn, ChatResult, AgentInfo, Language, ReminderChannel,
    ReminderPurpose, ReadingLevel, ContextTask,
)

def warm_up() -> None:
    """Build the knowledge-base index and the LLM client. Called once at app start-up.
    Every other function also initialises lazily, so calling this is optional."""

# ---- status ----------------------------------------------------------------------------
def llm_status() -> LlmStatus:
    """Current mode and the reason. Must not make a network call on every invocation:
    mode is decided from settings (+ the last live-call error, if any)."""

def agent_roster() -> list[AgentInfo]:
    """The 8 agents in contracts.AGENT_ORDER order."""

# ---- knowledge base ----------------------------------------------------------------------
def kb_stats() -> KbStats: ...
def kb_documents(category: str | None = None) -> list[KbDocument]: ...
def kb_document(doc_id: str) -> KbDocumentDetail:
    """Raises KeyError(doc_id) if unknown (backend maps to 404)."""
def kb_search(query: str, k: int = 5, category: str | None = None) -> KbSearchResponse:
    """Hybrid BM25 + TF-IDF search. Empty or stop-word-only query returns results == []."""

# ---- deterministic recommendations (never calls the LLM, < 50 ms) --------------------------
def recommend_interventions(context: PatientContext) -> list[RecommendedIntervention]:
    """Rule engine: maps risk tier, drivers, diagnoses, medications and context flags to catalog
    interventions with a rationale and citations retrieved from the knowledge base.
    Used at scoring time for every patient (worklist suggestions) and by the planner agent in
    offline mode. Ordered urgent -> high -> routine. Typical sizes: low 1-2, moderate 2-3,
    high 4-6, critical 5-7 items. No duplicate `type`. `source` is "rules"."""

def summarize_plan(context: PatientContext, interventions: list[RecommendedIntervention]) -> dict[str, Any]:
    """Deterministic plan header for a rules plan:
    {"summary": str, "rationale": str (markdown with [C#]), "goals": list[str], "citations": list[Citation]}"""

# ---- multi-agent pipeline -------------------------------------------------------------------
def run_care_pipeline(
    context: PatientContext,
    *,
    language: Language = "en",
    on_step: StepCallback | None = None,
    force_offline: bool = False,
    step_delay_ms: int = 0,
) -> CarePipelineResult:
    """Runs orchestrator -> risk_analyst -> evidence_retriever -> intervention_planner ->
    medication_safety -> discharge_writer -> followup_coordinator -> safety_critic (-> one optional
    planner revision, appended as extra steps) -> orchestrator (final assembly).
    Calls on_step synchronously, in order, twice per step (started, then completed/failed).
    Blocking; takes 1-3 s offline (plus step_delay_ms per step, used by the API so the live trace is
    watchable; the seed script passes 0) and up to about 2 minutes live.
    A failing agent never aborts the run: the step falls back to the offline engine (recorded with
    mode "offline" and `error` set) or is marked "failed" with a safe default output.
    Exceptions raised by on_step are caught and ignored."""

# ---- single-shot generators -------------------------------------------------------------------
def generate_discharge_summary(
    context: PatientContext,
    language: Language = "en",
    *,
    reading_level: ReadingLevel = "simple",
    force_offline: bool = False,
) -> DischargeSummaryDraft: ...

def rebuild_plain_text(draft: DischargeSummaryDraft) -> str:
    """Re-render `plain_text` after a human edited sections/medications (pure formatting)."""

def generate_reminder(
    context: PatientContext,
    *,
    channel: ReminderChannel,
    purpose: ReminderPurpose,
    language: Language = "en",
    task: ContextTask | None = None,
    force_offline: bool = False,
) -> ReminderDraft: ...

def chat(
    message: str,
    *,
    history: list[ChatTurn] | None = None,
    context: PatientContext | None = None,
    force_offline: bool = False,
) -> ChatResult: ...

def chat_suggestions(context: PatientContext | None = None) -> list[str]:
    """4-6 starter questions; patient-aware when a context is given."""
```

Behavioural contract:

- **Mode honesty.** Each output's `mode` / `model` says how it was actually produced. Live -> offline fallback is silent to the caller but visible in the data (`mode: "offline"`, step `error`, `llm_status().last_error`).
- **Grounding.** Every `RecommendedIntervention`, `MedicationFinding`, discharge summary and grounded chat answer carries at least one `Citation` when a relevant passage exists (score above the retrieval floor). Citation ids are `C1..Cn`, unique within one returned object (`CarePipelineResult.citations` is the union, renumbered consistently across plan, medication review and summary).
- **Safety constraints in every mode.** No medication doses or dose changes are invented; text says "as written on your prescription". No diagnosis that is not in the context. Patient-facing text contains no risk percentages. Every patient-facing artefact ends with the review disclaimer.
- **Discharge summary.** Always 7 sections in the order of the `SummarySection.key` literal. `warning_signs` are condition-specific (from diagnoses groups and medications: heart failure, COPD, diabetes / insulin, kidney, surgical wound, general). `medications` lists every `ContextMedication`. `clinician_summary` is English regardless of `language`. Offline non-English output comes from the phrasebook (`translation_method = "template_phrasebook"`); drug names, phone numbers and dates stay in Latin script.
- **Reminders.** SMS body <= 320 characters, WhatsApp <= 700, email has a `subject`. Contain the patient's first name, the hospital name and `care_team.callback_phone`; never contain diagnoses or risk levels (privacy on shared phones).
- **Chat.** Answers only from retrieved passages and the supplied patient context. Refuses (politely, `grounded = false`, no citations) when neither supports an answer. Never gives a definitive treatment order: phrases as guidance for the clinician.
- **Critic** (`safety_critic`) hard checks, deterministic in both modes: `all_top_drivers_addressed` (each of the top 3 risk-increasing drivers is linked by at least one intervention or explicitly noted as non-modifiable), `citations_present`, `no_dose_instructions` (regex over generated text), `medication_consistency` (every active drug appears in the summary; nothing else is named), `followup_within_48h_for_high_risk`, `language_matches_request`, `review_disclaimer_present`, `reading_level` (average sentence length for English). `verdict` is `needs_revision` if any `blocker`, `pass_with_warnings` if any `warning`, else `pass`. On `needs_revision` the orchestrator re-runs the planner once with the findings and sets `revised = True`.

Example `AgentStepEvent` passed to `on_step`:

```python
{"event": "step_completed",
 "step": {"index": 2, "agent": "evidence_retriever", "agent_name": "Evidence Retriever",
          "role": "Finds the guideline passages that apply to this patient", "status": "completed",
          "input_summary": "4 queries built from drivers (prior admissions, insulin change, polypharmacy) and diagnoses (heart failure, CKD)",
          "output_summary": "Retrieved 9 passages from 6 documents. Strongest: Home Visit Criteria, Medication Reconciliation, Heart Failure Discharge Protocol.",
          "output": {"queries": ["frequent readmissions follow-up", "insulin dose change discharge teaching"], "passages": 9, "documents": 6},
          "citations": [{"id": "C1", "doc_id": "home-visit-criteria", "doc_title": "Home Visit Criteria",
                         "section": "Who should receive a home visit", "chunk_id": "home-visit-criteria#2",
                         "snippet": "Offer a home visit within 72 hours to patients with two or more admissions...", "score": 0.83}],
          "tools_used": [{"name": "kb_search", "args_summary": "4 queries, k=4", "result_summary": "9 unique chunks"}],
          "mode": "offline", "model": None, "started_at": "2026-11-28T10:10:01Z",
          "completed_at": "2026-11-28T10:10:01Z", "duration_ms": 38, "tokens": None, "error": None}}
```

Example `RecommendedIntervention`:

```python
{"type": "medication_reconciliation", "title": "Pharmacist medication reconciliation",
 "description": "Reconcile all 21 medications before discharge; confirm the increased insulin dose and review metformin given kidney disease.",
 "rationale": "21 medications with an insulin dose change during the stay: reconciliation before discharge reduces discrepancies [C1].",
 "priority": "urgent", "linked_drivers": ["num_medications", "insulin", "med_change", "polypharmacy"],
 "owner_role": "pharmacist", "due_in_days": 0,
 "citations": [{"id": "C1", "doc_id": "medication-reconciliation", "doc_title": "Medication Reconciliation at Discharge",
                "section": "When reconciliation is mandatory", "chunk_id": "medication-reconciliation#1",
                "snippet": "Pharmacist-led reconciliation is required for patients on 10 or more medications or with any insulin change...", "score": 0.86}],
 "source": "rules"}
```

Knowledge-base file format (`backend/knowledge_base/<doc_id>.md`):

```markdown
---
title: Transitional Care Protocol
category: transitions
tags: [transitional care, follow-up, discharge planning]
source: CareBridge General Hospital internal protocol (synthetic, written for this demo; informed by published transitional-care practice)
updated: 2026-10-01
---
# Transitional Care Protocol
## Purpose
...
```

Documents are synthetic hospital protocols written by the team; the `source` line must say so. Do not attribute text to real guideline bodies as quotations.

---

## 3. Backend -> AI: the patient context

`backend/app/services/context.py` (owner: backend):

```python
def build_patient_context(encounter_id: int, conn: sqlite3.Connection | None = None) -> PatientContext:
    """Assemble the full context for one encounter. Raises LookupError if the encounter is unknown."""
```

### 3.1 Example `PatientContext`

```python
{
  "patient": {"id": 6204, "mrn": "MRN-0042187", "name": "Asha Kulkarni", "first_name": "Asha", "age": 74,
              "age_band": "[70-80)", "gender": "Female", "race": "Asian", "preferred_language": "mr",
              "phone": "+91 98200 10421", "email": "asha.kulkarni@example.org",
              "lives_alone": True, "has_caregiver": False, "transport_barrier": False},
  "encounter": {"id": 6241, "status": "inpatient", "department": "Cardiology", "admit_date": "2026-11-22",
                "discharge_date": None, "expected_discharge_date": "2026-11-29", "length_of_stay": 7,
                "admission_type": "Emergency", "admission_source": "Emergency room",
                "discharge_disposition": "Discharged to home", "payer": "Medicare",
                "attending_clinician": "Dr. Meera Iyer", "coordinator": None},
  "features": { ... contracts.EXAMPLE_FEATURES ... },
  "diagnoses": [{"position": 1, "code": "428", "description": "Heart failure", "group": "Circulatory"},
                {"position": 2, "code": "250.02", "description": "Diabetes mellitus", "group": "Diabetes"},
                {"position": 3, "code": "585", "description": "Chronic kidney disease", "group": "Genitourinary"}],
  "medications": [{"name": "insulin", "drug_class": "Insulin", "status": "Up", "change_text": "dose increased"},
                  {"name": "metformin", "drug_class": "Biguanide", "status": "Steady", "change_text": "continued, no change"}],
  "risk": {"probability": 0.4127, "risk_score": 41, "percentile": 98.7, "tier": "critical",
           "baseline_probability": 0.1123, "model_version": "readmit-lr-2026.11.28",
           "drivers": [ ... RiskDriver ... ], "review_status": "pending", "effective_tier": "critical"},
  "flags": {"lives_alone": True, "no_caregiver": True, "transport_barrier": False, "non_english_speaker": True,
            "polypharmacy": True, "ama_discharge": False, "elderly": False, "frequent_admissions": True,
            "frequent_ed": True, "on_insulin": True, "poor_glycemic_control": True, "long_stay": True,
            "discharged_home": True},
  "existing_plan": None,
  "followup_tasks": [],
  "care_team": {"hospital_name": "CareBridge General Hospital", "callback_phone": "+91 20 5550 0100",
                "coordinator_name": None, "clinician_name": "Dr. Meera Iyer"},
  "today": "2026-11-28"
}
```

### 3.2 Field rules

- `patient.age` is the synthetic exact age; `age_band` equals `features["age_band"]`.
- `diagnoses`: one entry per non-null `diag_1..3`, using `codes.icd9_description` and `codes.diagnosis_group`.
- `medications`: one entry per item of `features["medications"]`, insulin first, then alphabetical. `change_text`: `Up` -> "dose increased", `Down` -> "dose decreased", `Steady` -> "continued, no change".
- `risk` is the current assessment. If the model is unavailable the backend does not call the AI layer.
- `existing_plan` is the newest plan version or `None`. `followup_tasks` are open tasks plus the last 5 closed ones.
- `encounter.length_of_stay` equals `features["time_in_hospital"]`.

### 3.3 Calling pattern for an agent run (backend)

```python
def _worker(run_id: int, encounter_id: int, language: str, force_offline: bool) -> None:
    conn = db.connect()
    context = build_patient_context(encounter_id, conn)
    def on_step(event):                       # called in this thread
        agent_runs.upsert_step(conn, run_id, event["step"])      # unique on (run_id, step_index)
        broker.publish(run_id, event["event"], event["step"])    # feeds the SSE stream
    try:
        result = ai_service.run_care_pipeline(context, language=language, on_step=on_step,
                                              force_offline=force_offline, step_delay_ms=450)
        agent_runs.persist_result(conn, run_id, encounter_id, result)   # plan + summary + reminders as drafts
        broker.publish(run_id, "run_completed", agent_runs.get(conn, run_id))
    except Exception as exc:
        agent_runs.mark_failed(conn, run_id, str(exc))
        broker.publish(run_id, "run_failed", agent_runs.get(conn, run_id))
```

### 3.4 Flag definitions (computed by the backend, relied on by the AI rule engine)

| Flag | True when |
|---|---|
| `lives_alone` | `patient.lives_alone` |
| `no_caregiver` | not `patient.has_caregiver` |
| `transport_barrier` | `patient.transport_barrier` |
| `non_english_speaker` | `patient.preferred_language != "en"` |
| `polypharmacy` | `num_medications >= 15` |
| `ama_discharge` | `discharge_disposition_id == 7` |
| `elderly` | `patient.age >= 75` |
| `frequent_admissions` | `number_inpatient >= 2` |
| `frequent_ed` | `number_emergency >= 2` |
| `on_insulin` | `"insulin" in medications` |
| `poor_glycemic_control` | `a1c_result == ">8"` or `max_glu_serum == ">300"` |
| `long_stay` | `time_in_hospital >= 7` |
| `discharged_home` | `discharge_disposition_id in codes.HOME_DISPOSITIONS` |

`catalog.trigger_hints` use these flag names, `DRIVER_FEATURES` keys, `tier:<tier>` and `diag_group:<group>` (any of the three diagnoses in that group).

---

## 4. Mapping internal shapes to the REST API (backend)

| Internal (contracts.py) | REST type (API_CONTRACT.md) | Notes |
|---|---|---|
| `PatientFeatures` | `PatientFeatures` | identical |
| `RiskPrediction` + DB review fields | `RiskAssessment` | adds ids, `effective_tier`, review fields |
| `WhatIfResult` | `WhatIfResponse` | identical |
| `ModelCard` | `ModelCard` | identical; `dataset` has the keys of `ModelDatasetInfo` |
| `RecommendedIntervention` | `Intervention` | persisted row; `due_date` computed; status `proposed` |
| `PlanDraft` + `CriticReport` + `MedicationReview` | `InterventionPlan` | from `CarePipelineResult.plan / .critic / .medication_review / .risk_narrative` |
| `DischargeSummaryDraft` | `DischargeSummary.content` | stored whole in `content_json` |
| `ReminderDraft` | `Reminder` | `recipient` from patient; `scheduled_for` from `send_offset_days` when discharged |
| `AgentStep` | `AgentStep` | identical |
| `CarePipelineResult` | `AgentRun.result` (`AgentRunResult`) + linked rows | `steps` stored in `agent_steps` |
| `ChatResult` | `ChatResponse.message` | backend stores both turns and passes the last 10 turns as `history` |
| `KbDocument`, `KbDocumentDetail`, `KbSearchResponse`, `LlmStatus`, `AgentInfo`, `Citation` | same names | identical |
| `catalog.InterventionCatalogItem` | `InterventionCatalogItem` | identical |

---

## 5. LLM implementation notes (AI engineer)

- Official `anthropic` Python SDK (installed: 2.x), sync client, key from `settings.anthropic_api_key`, model from `settings.anthropic_model` (default `claude-opus-5-5`; `settings.anthropic_fast_model` for short drafts). Client timeout `settings.llm_timeout_seconds`, `max_tokens = settings.llm_max_tokens`.
- Current-generation model constraints: do **not** send `temperature`, `top_p` or `top_k`; do not send `thinking: {"type": "enabled", "budget_tokens": ...}` (omit `thinking` or use `{"type": "adaptive"}`); do not prefill the assistant turn; do not force `tool_choice` to `any` / a named tool. To get JSON, instruct the format in the system prompt (or use structured outputs via `output_config.format`) and parse defensively; on a parse failure retry once, then fall back to the offline engine for that step.
- Always check `response.stop_reason` before reading content; treat `"refusal"` and `"max_tokens"` as a failed step (fallback to offline).
- Catch SDK errors most-specific first (`anthropic.AuthenticationError`, `anthropic.RateLimitError`, `anthropic.APIStatusError`, `anthropic.APIConnectionError`), record the message in `llm_status().last_error`, fall back. An authentication error switches the whole process to offline until restart (do not hammer a bad key).
- Verify method names and parameters against the installed SDK; do not guess from memory.
- There is no API key on the build machine. The live path must still be implemented, and unit-tested with a fake client object injected into the wrapper (same interface as `client.messages.create`).

---

## Appendix: `backend/app/contracts.py` (frozen)

```python
"""Cross-team data contracts (TypedDicts). FROZEN, architect-owned.

These are the exact dict shapes that cross the ML <-> Backend <-> AI boundaries.
All values are plain JSON-serialisable Python (str, int, float, bool, None, list, dict):
no numpy scalars, no pandas objects, no datetime objects (use ISO-8601 strings).

Function signatures that use these types are specified in docs/INTERNAL_INTERFACES.md.
The REST API (docs/API_CONTRACT.md) re-exposes most of these shapes one-to-one, so field
names here match the TypeScript interfaces in frontend/src/types/api.ts.
"""
from __future__ import annotations

from typing import Any, Callable, Final, Literal, NotRequired, TypedDict

# ======================================================================================
# 0. Shared literals
# ======================================================================================

RiskTier = Literal["low", "moderate", "high", "critical"]
RISK_TIERS: Final[tuple[str, ...]] = ("low", "moderate", "high", "critical")

LlmMode = Literal["live", "offline"]
Language = Literal["en", "hi", "mr", "ta", "te", "bn", "es"]
LANGUAGES: Final[dict[str, str]] = {
    "en": "English",
    "hi": "Hindi",
    "mr": "Marathi",
    "ta": "Tamil",
    "te": "Telugu",
    "bn": "Bengali",
    "es": "Spanish",
}

MedStatus = Literal["No", "Steady", "Up", "Down"]
DriverDirection = Literal["increases", "decreases"]
DriverCategory = Literal["utilization", "clinical", "medication", "lab", "demographic", "discharge", "admission"]
OwnerRole = Literal["coordinator", "clinician", "pharmacist", "nurse", "social_worker"]
InterventionPriority = Literal["urgent", "high", "routine"]
ReminderChannel = Literal["sms", "whatsapp", "email"]
ReminderPurpose = Literal[
    "appointment_reminder", "medication_reminder", "followup_call_notice",
    "missed_followup", "wellness_check", "discharge_instructions",
]
ReadingLevel = Literal["simple", "standard"]

# ======================================================================================
# 1. Canonical patient features (model input)  -- ML <-> Backend <-> AI
# ======================================================================================


class PatientFeatures(TypedDict):
    """The canonical model-input dict for ONE encounter. Every key is always present
    after `app.ml.features.normalize_features`. Stored as JSON in encounters.features_json.
    Field names follow the UCI dataset columns unless noted."""

    race: str                       # one of codes.RACES ("?" in the raw data -> "Unknown")
    gender: str                     # one of codes.GENDERS ("Unknown/Invalid" -> "Unknown")
    age_band: str                   # one of codes.AGE_BANDS, raw column `age`, e.g. "[70-80)"
    admission_type_id: int          # key of codes.ADMISSION_TYPES
    discharge_disposition_id: int   # key of codes.DISCHARGE_DISPOSITIONS (planned disposition while inpatient)
    admission_source_id: int        # key of codes.ADMISSION_SOURCES
    time_in_hospital: int           # length of stay in days, 1..14 (clamped)
    payer_code: str                 # key of codes.PAYER_CODES ("?" -> "Unknown")
    medical_specialty: str          # raw dataset string, "?" -> "Unknown"
    num_lab_procedures: int         # 0..132
    num_procedures: int             # 0..6
    num_medications: int            # 1..81 distinct medications administered
    number_outpatient: int          # outpatient visits in the prior year
    number_emergency: int           # emergency visits in the prior year
    number_inpatient: int           # inpatient admissions in the prior year
    diag_1: str | None              # primary ICD-9 code, e.g. "428"; None when missing ("?")
    diag_2: str | None
    diag_3: str | None
    number_diagnoses: int           # 1..16
    max_glu_serum: str              # one of codes.GLUCOSE_RESULTS (raw "None"/NaN -> "NotMeasured")
    a1c_result: str                 # one of codes.A1C_RESULTS, raw column `A1Cresult`
    #: Only drugs whose status is not "No". Keys are codes.MEDICATION_NAMES, values
    #: "Steady" | "Up" | "Down". Example: {"insulin": "Up", "metformin": "Steady"}
    medications: dict[str, str]
    med_change: bool                # raw column `change` == "Ch"
    diabetes_med: bool              # raw column `diabetesMed` == "Yes"


#: Example (also used in tests). A typical high-risk patient.
EXAMPLE_FEATURES: Final[PatientFeatures] = {
    "race": "Caucasian",
    "gender": "Female",
    "age_band": "[70-80)",
    "admission_type_id": 1,
    "discharge_disposition_id": 1,
    "admission_source_id": 7,
    "time_in_hospital": 7,
    "payer_code": "MC",
    "medical_specialty": "InternalMedicine",
    "num_lab_procedures": 58,
    "num_procedures": 1,
    "num_medications": 21,
    "number_outpatient": 0,
    "number_emergency": 2,
    "number_inpatient": 3,
    "diag_1": "428",
    "diag_2": "250.02",
    "diag_3": "585",
    "number_diagnoses": 9,
    "max_glu_serum": "NotMeasured",
    "a1c_result": ">8",
    "medications": {"insulin": "Up", "metformin": "Steady"},
    "med_change": True,
    "diabetes_med": True,
}

#: Closed vocabulary of RiskDriver.feature values. The model may use any internal feature
#: engineering, but contributions MUST be aggregated to exactly these keys (one-hot columns
#: and engineered features summed into their parent key).
DRIVER_FEATURES: Final[dict[str, DriverCategory]] = {
    "number_inpatient": "utilization",
    "number_emergency": "utilization",
    "number_outpatient": "utilization",
    "time_in_hospital": "clinical",
    "num_medications": "medication",
    "num_lab_procedures": "clinical",
    "num_procedures": "clinical",
    "number_diagnoses": "clinical",
    "primary_diagnosis": "clinical",        # diag_1 (code + group)
    "secondary_diagnoses": "clinical",      # diag_2 + diag_3
    "a1c_result": "lab",
    "max_glu_serum": "lab",
    "insulin": "medication",
    "oral_diabetes_meds": "medication",     # all non-insulin drugs in `medications`
    "med_change": "medication",
    "diabetes_med": "medication",
    "age_band": "demographic",
    "gender": "demographic",
    "race": "demographic",
    "payer_code": "demographic",
    "admission_type": "admission",          # admission_type_id
    "admission_source": "admission",        # admission_source_id
    "medical_specialty": "admission",
    "discharge_disposition": "discharge",   # discharge_disposition_id
}

#: Drivers a care team can act on (drives intervention matching and the UI "modifiable" chip).
MODIFIABLE_DRIVER_FEATURES: Final[frozenset[str]] = frozenset({
    "num_medications", "a1c_result", "max_glu_serum", "insulin", "oral_diabetes_meds",
    "med_change", "diabetes_med", "discharge_disposition", "time_in_hospital",
})


class FeatureSpec(TypedDict):
    """Describes one PatientFeatures key for forms, CSV validation and the what-if simulator."""

    key: str                                    # PatientFeatures key
    label: str                                  # "Prior inpatient admissions (last year)"
    type: Literal["int", "category", "bool", "icd9", "medications"]
    required: bool
    default: Any
    min: NotRequired[int]
    max: NotRequired[int]
    choices: NotRequired[list[dict[str, Any]]]  # [{"value": 1, "label": "Emergency"}, ...]
    what_if_editable: bool                      # shown as a control in the what-if simulator
    help: str


# ======================================================================================
# 2. ML outputs  -- ML -> Backend / AI
# ======================================================================================


class RiskDriver(TypedDict):
    rank: int                   # 1 = largest absolute contribution
    feature: str                # key of DRIVER_FEATURES
    label: str                  # "Prior inpatient admissions"
    value: str                  # display value, "3 in the past year"
    contribution: float         # signed, in log-odds units relative to the average patient
    contribution_pct: float     # share of the sum of |contribution| over ALL features, 0..100
    direction: DriverDirection  # "increases" when contribution > 0
    category: DriverCategory
    modifiable: bool
    explanation: str            # one plain-English sentence, clinician-facing


class RiskPrediction(TypedDict):
    probability: float              # calibrated P(readmission < 30 days), 0..1, rounded to 4 dp
    risk_score: int                 # round(probability * 100), 0..100
    percentile: float               # percentile of this probability in the validation distribution, 0..100
    tier: RiskTier
    baseline_probability: float     # cohort base rate (prevalence in training data)
    model_version: str              # e.g. "readmit-lr-2026.11.28"
    drivers: list[RiskDriver]       # top_k by |contribution|, sorted by rank; [] if with_drivers=False


class WhatIfChange(TypedDict):
    feature: str        # PatientFeatures key (dotted for meds: "medications.insulin")
    label: str
    before: str
    after: str


class WhatIfResult(TypedDict):
    baseline: RiskPrediction
    scenario: RiskPrediction
    delta_probability: float        # scenario - baseline (negative = improvement)
    relative_change_pct: float      # 100 * delta / baseline.probability
    tier_changed: bool
    changes: list[WhatIfChange]
    scenario_features: PatientFeatures


class TierThresholds(TypedDict):
    """Lower probability bound of each tier (inclusive). low is always 0.0."""

    moderate: float
    high: float
    critical: float


class CurvePoint(TypedDict):
    x: float
    y: float
    threshold: NotRequired[float]


class CalibrationBin(TypedDict):
    bin_lower: float
    bin_upper: float
    mean_predicted: float
    observed_rate: float
    count: int


class ConfusionAtThreshold(TypedDict):
    label: str              # "high+ (review required)" | "moderate+" | "critical"
    threshold: float
    tp: int
    fp: int
    tn: int
    fn: int
    precision: float
    recall: float
    specificity: float
    f1: float
    flagged_pct: float      # share of test encounters at or above the threshold, 0..100


class GlobalImportance(TypedDict):
    feature: str            # key of DRIVER_FEATURES
    label: str
    importance: float       # mean |contribution| on the test set (log-odds)
    importance_pct: float   # normalised so all features sum to 100
    category: DriverCategory


class FairnessSlice(TypedDict):
    attribute: Literal["gender", "race", "age_group", "payer"]
    group: str              # "Female", "AfricanAmerican", "65+", "Medicare"
    n: int
    prevalence: float       # observed 30-day readmission rate in the slice
    mean_predicted: float
    roc_auc: float | None   # None when the slice is too small (< 200 rows or one class)
    flagged_pct: float      # share flagged high+critical, 0..100
    recall: float | None    # at the high threshold
    precision: float | None


class TierSummary(TypedDict):
    tier: RiskTier
    min_probability: float
    max_probability: float | None   # None for critical
    share_pct: float                # share of test encounters in the tier
    observed_rate: float            # observed 30-day readmission rate in the tier (test set)
    lift: float                     # observed_rate / overall prevalence


class ModelBenchmark(TypedDict):
    name: str               # "Logistic regression (deployed)", "Gradient boosting", "Prior-admissions-only baseline"
    roc_auc: float
    pr_auc: float
    brier: float
    deployed: bool


class ModelMetrics(TypedDict):
    roc_auc: float
    pr_auc: float
    brier: float
    log_loss: float
    prevalence: float       # positive rate in the test set
    n_test: int


class ModelCard(TypedDict):
    """backend/app/ml/artifacts/model_card.json. Every number is computed by
    scripts/train_model.py from the held-out test split. Nothing is hand-written."""

    model_version: str
    algorithm: str                      # "Logistic regression (L2) with isotonic calibration"
    explanation_method: str             # "Exact additive log-odds contributions, grouped by source feature"
    trained_at: str                     # ISO datetime
    dataset: dict[str, Any]             # {name, source_url, n_encounters_raw, n_encounters_used, n_patients,
                                        #  n_train, n_validation, n_test, exclusions: [str], target, positive_rate,
                                        #  split: "grouped by patient_nbr, 70/10/20"}
    features: list[FeatureSpec]
    thresholds: TierThresholds
    tier_policy: str                    # human sentence describing how thresholds were chosen
    tiers: list[TierSummary]
    metrics: ModelMetrics
    roc_curve: list[CurvePoint]         # x = FPR, y = TPR, about 50 points
    pr_curve: list[CurvePoint]          # x = recall, y = precision, about 50 points
    calibration: list[CalibrationBin]   # 10 quantile bins
    confusion: list[ConfusionAtThreshold]
    global_importance: list[GlobalImportance]   # sorted desc, all DRIVER_FEATURES
    fairness: list[FairnessSlice]
    benchmarks: list[ModelBenchmark]
    score_distribution: list[dict[str, Any]]    # [{bin_lower, bin_upper, count, readmitted}] 20 bins on the test set
    intended_use: str
    limitations: list[str]


# ======================================================================================
# 3. RAG shapes  -- AI -> Backend
# ======================================================================================


class Citation(TypedDict):
    id: str                 # "C1", "C2"... unique within one generated artefact; cited in text as [C1]
    doc_id: str             # knowledge-base file stem, e.g. "transitional-care"
    doc_title: str          # "Transitional Care Protocol"
    section: str            # heading path, "Follow-up timing > High-risk patients"
    chunk_id: str           # "transitional-care#3"
    snippet: str            # <= 320 chars of the retrieved passage
    score: float            # retrieval score 0..1 (normalised hybrid)


class KbDocument(TypedDict):
    doc_id: str
    title: str
    category: str           # "transitions" | "medication" | "condition" | "safety" | "social" | "communication" | "operations"
    tags: list[str]
    summary: str
    source: str             # provenance line from the file front-matter
    chunk_count: int
    word_count: int
    updated_at: str         # ISO date from front-matter


class KbChunk(TypedDict):
    chunk_id: str
    section: str
    text: str


class KbDocumentDetail(KbDocument):
    content: str            # full markdown body (front-matter stripped)
    chunks: list[KbChunk]


class KbSearchResult(TypedDict):
    chunk_id: str
    doc_id: str
    doc_title: str
    category: str
    section: str
    text: str               # full chunk text
    snippet: str            # <= 320 chars, centred on the best-matching sentence
    score: float            # 0..1 normalised hybrid score
    bm25_score: float
    tfidf_score: float
    matched_terms: list[str]


class KbSearchResponse(TypedDict):
    query: str
    method: str             # "hybrid (BM25 + TF-IDF cosine, reciprocal rank fusion)"
    total_chunks: int
    duration_ms: int
    results: list[KbSearchResult]


class KbStats(TypedDict):
    documents: int
    chunks: int
    vocabulary: int
    method: str


# ======================================================================================
# 4. Patient context  -- Backend -> AI
# ======================================================================================


class ContextPatient(TypedDict):
    id: int
    mrn: str                        # "MRN-0042187"
    name: str                       # synthetic
    first_name: str
    age: int
    age_band: str
    gender: str
    race: str
    preferred_language: Language
    phone: str                      # synthetic
    email: str                      # synthetic
    lives_alone: bool               # synthetic social screening
    has_caregiver: bool             # synthetic social screening
    transport_barrier: bool         # synthetic social screening


class ContextEncounter(TypedDict):
    id: int
    status: Literal["inpatient", "discharged"]
    department: str                 # one of codes.DEPARTMENTS
    admit_date: str                 # "YYYY-MM-DD"
    discharge_date: str | None      # actual, None while inpatient
    expected_discharge_date: str | None
    length_of_stay: int
    admission_type: str             # label from codes.ADMISSION_TYPES
    admission_source: str
    discharge_disposition: str
    payer: str
    attending_clinician: str | None
    coordinator: str | None


class ContextDiagnosis(TypedDict):
    position: int                   # 1 = primary
    code: str
    description: str                # codes.icd9_description
    group: str                      # codes.diagnosis_group


class ContextMedication(TypedDict):
    name: str                       # "insulin"
    drug_class: str                 # codes.MEDICATION_CLASSES
    status: Literal["Steady", "Up", "Down"]
    change_text: str                # "dose increased" | "dose decreased" | "continued, no change"


class ContextTask(TypedDict):
    id: int
    type: str                       # catalog type or "custom"
    title: str
    due_at: str                     # ISO datetime
    status: str
    outcome: str | None


class ContextPlanIntervention(TypedDict):
    type: str
    title: str
    status: str
    priority: InterventionPriority


class ContextPlan(TypedDict):
    id: int
    status: str                     # plan status, see ARCHITECTURE section 7
    source: Literal["rules", "agents", "manual"]
    interventions: list[ContextPlanIntervention]


class ContextRisk(RiskPrediction):
    review_status: str              # risk flag review status
    effective_tier: RiskTier        # clinician override if any, else tier


class ContextCareTeam(TypedDict):
    hospital_name: str
    callback_phone: str
    coordinator_name: str | None
    clinician_name: str | None


class PatientContext(TypedDict):
    """Everything the AI layer knows about one encounter. Built by
    app.services.context.build_patient_context(encounter_id). The AI layer never
    touches the database."""

    patient: ContextPatient
    encounter: ContextEncounter
    features: PatientFeatures
    diagnoses: list[ContextDiagnosis]           # 0..3 items, position order
    medications: list[ContextMedication]        # only active drugs
    risk: ContextRisk
    #: Derived boolean flags the rule engine can rely on:
    #: lives_alone, no_caregiver, transport_barrier, non_english_speaker, polypharmacy
    #: (num_medications >= 15), ama_discharge (disposition 7), elderly (age >= 75),
    #: frequent_admissions (number_inpatient >= 2), frequent_ed (number_emergency >= 2),
    #: on_insulin, poor_glycemic_control (a1c ">8" or glucose ">300"), long_stay (LOS >= 7),
    #: discharged_home (disposition in codes.HOME_DISPOSITIONS)
    flags: dict[str, bool]
    existing_plan: ContextPlan | None
    followup_tasks: list[ContextTask]
    care_team: ContextCareTeam
    today: str                                  # "YYYY-MM-DD" (server local date)


# ======================================================================================
# 5. AI outputs  -- AI -> Backend
# ======================================================================================


class LlmStatus(TypedDict):
    mode: LlmMode
    provider: str                   # "anthropic"
    model: str | None               # configured model id when live, None when offline
    key_present: bool
    reason: str                     # "ANTHROPIC_API_KEY is set" | "No ANTHROPIC_API_KEY found, using the offline rule and template engine" | "LLM_FORCE_OFFLINE=true" | "Last live call failed: ..."
    offline_engine: str             # "Rule + template engine grounded in retrieved guidelines"
    last_error: str | None
    last_checked_at: str            # ISO datetime


class RecommendedIntervention(TypedDict):
    type: str                       # catalog.INTERVENTION_TYPES key
    title: str                      # defaults to the catalog label, may be personalised
    description: str                # what exactly to do for THIS patient
    rationale: str                  # why, referencing drivers and evidence, with [C#] markers
    priority: InterventionPriority
    linked_drivers: list[str]       # DRIVER_FEATURES keys and/or context flag names
    owner_role: OwnerRole
    due_in_days: int                # relative to discharge date (0 = before discharge)
    citations: list[Citation]
    source: Literal["rules", "agent"]


class ToolCall(TypedDict):
    name: str                       # "kb_search", "risk_drivers", "catalog_lookup", "med_rules", ...
    args_summary: str
    result_summary: str


class TokenUsage(TypedDict):
    input_tokens: int
    output_tokens: int


AgentKey = Literal[
    "orchestrator", "risk_analyst", "evidence_retriever", "intervention_planner",
    "medication_safety", "discharge_writer", "followup_coordinator", "safety_critic",
]
AGENT_ORDER: Final[tuple[str, ...]] = (
    "orchestrator", "risk_analyst", "evidence_retriever", "intervention_planner",
    "medication_safety", "discharge_writer", "followup_coordinator", "safety_critic",
)


class AgentInfo(TypedDict):
    key: AgentKey
    name: str                       # "Risk Analyst"
    role: str                       # one-line role
    description: str                # 1-3 sentences
    tools: list[str]
    order: int                      # 0-based position in the pipeline


class AgentStep(TypedDict):
    index: int                      # 0-based, strictly increasing within a run
    agent: AgentKey
    agent_name: str
    role: str
    status: Literal["running", "completed", "failed", "skipped"]
    input_summary: str              # what the agent was given (1-3 sentences)
    output_summary: str             # what it produced (markdown allowed, <= 1200 chars); "" while running
    output: dict[str, Any] | None   # structured output of the agent (JSON-serialisable); None while running
    citations: list[Citation]
    tools_used: list[ToolCall]
    mode: LlmMode                   # the mode THIS step actually ran in
    model: str | None               # model id when live, None when offline
    started_at: str                 # ISO datetime
    completed_at: str | None
    duration_ms: int | None
    tokens: TokenUsage | None       # None when offline
    error: str | None


class AgentStepEvent(TypedDict):
    """Passed to the on_step callback. Emitted twice per step: once with
    event="step_started" (step.status == "running") and once with "step_completed"
    or "step_failed"."""

    event: Literal["step_started", "step_completed", "step_failed"]
    step: AgentStep


StepCallback = Callable[[AgentStepEvent], None]


class MedicationFinding(TypedDict):
    severity: Literal["info", "caution", "warning"]
    medication: str                 # drug name or "regimen"
    issue: str
    recommendation: str
    citations: list[Citation]


class MedicationReview(TypedDict):
    summary: str
    findings: list[MedicationFinding]
    reconciliation_required: bool


class CriticFinding(TypedDict):
    severity: Literal["info", "warning", "blocker"]
    category: Literal["safety", "completeness", "grounding", "consistency", "readability", "policy"]
    message: str
    recommendation: str


class CriticReport(TypedDict):
    verdict: Literal["pass", "pass_with_warnings", "needs_revision"]
    summary: str
    findings: list[CriticFinding]
    checks_run: list[str]           # names of the checks executed
    revised: bool                   # True if the orchestrator re-ran the planner after "needs_revision"


class SummarySection(TypedDict):
    key: Literal[
        "why_in_hospital", "what_we_did", "medications", "self_care",
        "warning_signs", "appointments", "contacts",
    ]
    heading: str                    # in the target language
    body: str                       # paragraph in the target language ("" allowed when items are used)
    items: list[str]                # bullet points in the target language


class SummaryMedication(TypedDict):
    name: str                       # drug name (kept in English / Latin script)
    instruction: str                # target language: what changed and how to take it
    status: Literal["Steady", "Up", "Down"]


class DischargeSummaryDraft(TypedDict):
    language: Language
    language_name: str
    reading_level: ReadingLevel
    title: str
    greeting: str
    sections: list[SummarySection]          # always the 7 keys, in the order of SummarySection.key
    medications: list[SummaryMedication]
    warning_signs: list[str]                # duplicated from the warning_signs section for UI emphasis
    clinician_summary: str                  # ENGLISH clinical discharge summary for the reviewer (not for the patient)
    plain_text: str                         # the whole patient document as printable plain text
    citations: list[Citation]
    mode: LlmMode
    model: str | None
    translation_method: Literal["none", "llm", "template_phrasebook"]
    disclaimer: str                         # target language: draft pending clinician review / call us if unsure
    generated_at: str


class ReminderDraft(TypedDict):
    channel: ReminderChannel
    purpose: ReminderPurpose
    language: Language
    subject: str | None             # email only
    body: str                       # sms <= 320 chars; whatsapp <= 700; email free
    send_offset_days: int | None    # suggested send day relative to discharge; None = send now
    related_task_type: str | None
    mode: LlmMode
    model: str | None
    generated_at: str


class PlanDraft(TypedDict):
    summary: str                    # 2-4 sentences for the clinician
    rationale: str                  # markdown with [C#] markers
    goals: list[str]
    interventions: list[RecommendedIntervention]    # ordered by priority


class ScheduleItem(TypedDict):
    intervention_type: str
    title: str
    owner_role: OwnerRole
    due_in_days: int
    channel: str


class PipelineUsage(TypedDict):
    llm_calls: int
    input_tokens: int
    output_tokens: int


class CarePipelineResult(TypedDict):
    mode: LlmMode                   # "live" only if every LLM-capable step ran live
    model: str | None
    started_at: str
    completed_at: str
    duration_ms: int
    steps: list[AgentStep]          # final state of every step, index order
    risk_narrative: str             # clinician-facing explanation of the risk (markdown)
    plan: PlanDraft
    medication_review: MedicationReview
    discharge_summary: DischargeSummaryDraft
    followup_schedule: list[ScheduleItem]
    reminders: list[ReminderDraft]
    critic: CriticReport
    citations: list[Citation]       # union of all citations, ids unique across the result
    usage: PipelineUsage


class ChatTurn(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class ChatResult(TypedDict):
    answer: str                     # markdown with [C#] markers
    citations: list[Citation]
    mode: LlmMode
    model: str | None
    used_patient_context: bool
    suggested_questions: list[str]  # 3 follow-up questions
    grounded: bool                  # False when no passage scored above the retrieval floor
    duration_ms: int
    tokens: TokenUsage | None
```
