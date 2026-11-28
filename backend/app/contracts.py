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
