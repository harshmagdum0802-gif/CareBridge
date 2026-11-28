# CareBridge AI: REST API contract

Base URL `/api`. JSON in, JSON out (`Content-Type: application/json`) unless stated. This file is the single source of truth for the HTTP surface. `frontend/src/types/api.ts` is generated from the `ts` blocks below (in order), so the interface names here are the names used in the frontend.

Legend: `?` after a query parameter means optional. Unless a status is given, success is `200`.

---

## 1. Conventions

- **Identity**: optional request header `X-User-Id: <users.id>`. Missing or unknown = user `1`. The acting user is recorded in the audit log and checked against review permissions (ARCHITECTURE section 7).
- **Timestamps**: ISO-8601 UTC strings `2026-11-28T09:30:00Z`. **Dates**: `YYYY-MM-DD`.
- **Probabilities and rates** are fractions `0..1`. Fields ending in `_pct` are `0..100`.
- **Nulls**: optional values are present with `null`, not omitted, in responses. In request bodies, omitted = unchanged.
- **Pagination**: `page` (1-based, default 1) and `page_size` (default 25, max 200). Response is `Paginated<T>`.
- **Sorting**: `sort=<field>` and `order=asc|desc` where listed.
- **Multi-value filters**: comma separated, for example `tier=high,critical`.
- **Errors**: every non-2xx response has the `ApiError` body.

| HTTP | `code` | When |
|---|---|---|
| 400 | `bad_request` | Malformed parameter or file |
| 403 | `forbidden` | Role not allowed to perform the review |
| 404 | `not_found` | Unknown id |
| 409 | `conflict` | Invalid state transition (for example approving a superseded plan) |
| 422 | `validation_error` | Body failed validation; `details.fields` maps field path to message |
| 500 | `internal_error` | Unexpected failure |
| 503 | `model_unavailable` | Model artifact not trained / not loaded |

```ts
/* ============================================================================
 * CareBridge AI - API types. GENERATED from docs/API_CONTRACT.md. Do not edit
 * shapes by hand: change the contract and regenerate.
 * ========================================================================== */

export type ISODateTime = string;
export type ISODate = string;

export type RiskTier = 'low' | 'moderate' | 'high' | 'critical';
export type LlmMode = 'live' | 'offline';
export type Language = 'en' | 'hi' | 'mr' | 'ta' | 'te' | 'bn' | 'es';
export type UserRole = 'clinician' | 'coordinator' | 'pharmacist' | 'nurse' | 'social_worker' | 'admin';
export type OwnerRole = 'coordinator' | 'clinician' | 'pharmacist' | 'nurse' | 'social_worker';

export type ErrorCode =
  | 'bad_request'
  | 'forbidden'
  | 'not_found'
  | 'conflict'
  | 'validation_error'
  | 'internal_error'
  | 'model_unavailable';

export interface ApiError {
  error: {
    code: ErrorCode;
    message: string;
    details: Record<string, unknown> | null;
  };
}

export interface Paginated<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface UserRef {
  id: number;
  name: string;
  role: UserRole;
  initials: string;
}

export interface User extends UserRef {
  title: string;
  department: string | null;
  email: string;
}
```

```json
{ "error": { "code": "validation_error", "message": "Invalid request body", "details": { "fields": { "features.time_in_hospital": "must be between 1 and 14" } } } }
```

---

## 2. Health, system status, reference data, users

| Method | Path | Response |
|---|---|---|
| GET | `/api/health` | `Health` |
| GET | `/api/system/status` | `SystemStatus` |
| GET | `/api/system/reference` | `ReferenceData` (static lists for forms and filters; cache it) |
| GET | `/api/users` | `User[]`, optional `role?` filter |
| GET | `/api/users/me` | `User` resolved from `X-User-Id` |

```ts
// ---- 2. System ---------------------------------------------------------------

export interface Health {
  status: 'ok';
  time: ISODateTime;
  version: string;
}

export interface LlmStatus {
  mode: LlmMode;
  provider: string;
  /** Configured model id when live, null when offline. */
  model: string | null;
  key_present: boolean;
  /** Human-readable explanation of why this mode is active. */
  reason: string;
  offline_engine: string;
  last_error: string | null;
  last_checked_at: ISODateTime;
}

export interface TierThresholds {
  moderate: number;
  high: number;
  critical: number;
}

export interface ModelStatus {
  available: boolean;
  model_version: string | null;
  algorithm: string | null;
  trained_at: ISODateTime | null;
  roc_auc: number | null;
  pr_auc: number | null;
  brier: number | null;
  thresholds: TierThresholds | null;
}

export interface KnowledgeBaseStatus {
  documents: number;
  chunks: number;
  vocabulary: number;
  method: string;
}

export interface DatabaseStatus {
  patients: number;
  encounters: number;
  active_encounters: number;
  historical_encounters: number;
  seeded_at: ISODateTime | null;
}

export interface SystemStatus {
  app_name: string;
  app_version: string;
  hospital_name: string;
  llm: LlmStatus;
  model: ModelStatus;
  knowledge_base: KnowledgeBaseStatus;
  database: DatabaseStatus;
  /** Text of the persistent decision-support banner. */
  disclaimer: string;
  /** Bullet list shown on the settings screen: what is real data and what is synthetic. */
  data_provenance: string[];
  server_time: ISODateTime;
}

export interface Choice<V extends string | number = string> {
  value: V;
  label: string;
}

export type FeatureType = 'int' | 'category' | 'bool' | 'icd9' | 'medications';

export interface FeatureSpec {
  key: keyof PatientFeatures;
  label: string;
  type: FeatureType;
  required: boolean;
  default: unknown;
  min?: number;
  max?: number;
  choices?: Choice<string | number>[];
  what_if_editable: boolean;
  help: string;
}

export interface DepartmentRef {
  name: string;
  beds: number;
}

export interface TierInfo {
  tier: RiskTier;
  label: string;
  min_probability: number;
  max_probability: number | null;
  review_required: boolean;
  description: string;
}

export type InterventionCategory =
  | 'follow_up' | 'medication' | 'education' | 'home_care' | 'clinical' | 'social' | 'monitoring';
export type TaskChannel = 'phone' | 'in_person' | 'video' | 'internal' | 'message';

export interface InterventionCatalogItem {
  type: string;
  label: string;
  description: string;
  category: InterventionCategory;
  owner_role: OwnerRole;
  channel: TaskChannel;
  schedule_offsets_days: number[];
  est_cost: number;
  est_minutes: number;
  /** ASSUMED relative risk reduction (planning assumption, not a measured effect). */
  assumed_rrr: number;
  trigger_hints: string[];
  kb_tags: string[];
}

export interface ReferenceData {
  departments: DepartmentRef[];
  admission_types: Choice<number>[];
  discharge_dispositions: Choice<number>[];
  admission_sources: Choice<number>[];
  payers: Choice<string>[];
  races: string[];
  genders: string[];
  age_bands: string[];
  glucose_results: string[];
  a1c_results: string[];
  medications: { name: string; drug_class: string }[];
  diagnosis_groups: string[];
  /** Frequent ICD-9 codes with descriptions, for the diagnosis picker. */
  common_diagnoses: { code: string; description: string; group: string }[];
  languages: Choice<Language>[];
  tiers: TierInfo[];
  feature_schema: FeatureSpec[];
  intervention_catalog: InterventionCatalogItem[];
  task_outcomes: Choice<TaskOutcome>[];
  reminder_purposes: Choice<ReminderPurpose>[];
  users: User[];
  currency: string;
}
```

Example `GET /api/system/status` (no API key on the machine):

```json
{
  "app_name": "CareBridge AI - Readmission Risk & Care Coordination Assistant",
  "app_version": "1.0.0",
  "hospital_name": "CareBridge General Hospital",
  "llm": {
    "mode": "offline", "provider": "anthropic", "model": null, "key_present": false,
    "reason": "No ANTHROPIC_API_KEY found, using the offline rule and template engine",
    "offline_engine": "Rule + template engine grounded in retrieved guidelines",
    "last_error": null, "last_checked_at": "2026-11-28T09:30:00Z"
  },
  "model": {
    "available": true, "model_version": "readmit-lr-2026.11.28",
    "algorithm": "Logistic regression (L2) with isotonic calibration",
    "trained_at": "2026-11-28T08:02:11Z", "roc_auc": 0.0, "pr_auc": 0.0, "brier": 0.0,
    "thresholds": { "moderate": 0.0, "high": 0.0, "critical": 0.0 }
  },
  "knowledge_base": { "documents": 16, "chunks": 142, "vocabulary": 3890, "method": "hybrid (BM25 + TF-IDF cosine, reciprocal rank fusion)" },
  "database": { "patients": 6321, "encounters": 6360, "active_encounters": 360, "historical_encounters": 6000, "seeded_at": "2026-11-28T08:10:00Z" },
  "disclaimer": "Clinical decision support on de-identified public data. Synthetic names and contacts. Clinician review required.",
  "data_provenance": ["Clinical features and outcomes: UCI Diabetes 130-US Hospitals (real, de-identified)", "Names, contacts, dates, staff, beds, costs: synthetic"],
  "server_time": "2026-11-28T09:30:00Z"
}
```

Numeric model values in examples are placeholders (`0.0`): the real values come from `model_card.json`.

---

## 3. Patients, encounters, ingestion

An **encounter** is one hospital stay and is the unit of risk scoring, planning and follow-up. A patient's "current encounter" is the most recent one.

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/patients` | query below | `Paginated<PatientListItem>` |
| GET | `/api/patients/{patient_id}` | | `PatientDetail` |
| POST | `/api/patients` | `PatientCreate` | `201` `EncounterDetail` (created, scored, rules plan drafted) |
| GET | `/api/patients/upload/template` | | `text/csv` attachment `patient_upload_template.csv` |
| POST | `/api/patients/upload` | `multipart/form-data`, field `file` (CSV, max 2000 rows), optional field `status` = `inpatient` (default) or `discharged` | `CsvUploadResult` |
| GET | `/api/encounters/{encounter_id}` | | `EncounterDetail` |
| PATCH | `/api/encounters/{encounter_id}` | `EncounterUpdate` | `EncounterDetail` (re-scored if `features` changed) |
| POST | `/api/encounters/{encounter_id}/rescore` | none | `RiskAssessment` (new current assessment) |
| POST | `/api/encounters/{encounter_id}/discharge` | `DischargeRequest` | `EncounterDetail` (`409` if already discharged) |
| POST | `/api/encounters/{encounter_id}/outcome` | `OutcomeRequest` | `EncounterDetail` |
| GET | `/api/encounters/{encounter_id}/timeline` | | `TimelineEvent[]` newest first |

`GET /api/patients` query: `q?` (name, MRN or diagnosis text, case-insensitive substring), `cohort?` = `active` (default) | `historical` | `all`, `status?` = `inpatient` | `discharged`, `tier?` (multi, matches `effective_tier`), `department?` (multi), `coordinator_id?` (number or `none`), `outcome?`, `sort?` = `risk` (default) | `name` | `admit_date` | `discharge_date` | `department`, `order?` (default `desc`), `page?`, `page_size?`.

**CSV upload format.** Header row required. Columns are the **raw UCI dataset column names** (`race, gender, age, admission_type_id, discharge_disposition_id, admission_source_id, time_in_hospital, payer_code, medical_specialty, num_lab_procedures, num_procedures, num_medications, number_outpatient, number_emergency, number_inpatient, diag_1, diag_2, diag_3, number_diagnoses, max_glu_serum, A1Cresult, <23 drug columns>, change, diabetesMed`), so any slice of `diabetic_data.csv` can be uploaded unchanged. `age` is the band string such as `[70-80)` or a plain number. Missing columns take the feature defaults. Extra columns `encounter_id, patient_nbr, weight, readmitted` are ignored. Optional identity columns: `first_name, last_name, phone, email, preferred_language, department`. Rows that fail validation are reported and skipped; valid rows are still imported.

Discharging sets `status = discharged`, `discharge_date` (default today), recomputes task due dates that were relative to the expected date, and writes an audit entry. Recording an outcome sets `outcome` and, for `readmitted_30d`, `readmitted_at` (default today), and cancels pending tasks.

```ts
// ---- 3. Patients and encounters ----------------------------------------------

export type MedStatus = 'Steady' | 'Up' | 'Down';

/** Canonical model input for one encounter. Mirrors backend `contracts.PatientFeatures`. */
export interface PatientFeatures {
  race: string;
  gender: string;
  /** e.g. "[70-80)" */
  age_band: string;
  admission_type_id: number;
  discharge_disposition_id: number;
  admission_source_id: number;
  /** Length of stay in days, 1..14 */
  time_in_hospital: number;
  payer_code: string;
  medical_specialty: string;
  num_lab_procedures: number;
  num_procedures: number;
  num_medications: number;
  number_outpatient: number;
  number_emergency: number;
  number_inpatient: number;
  diag_1: string | null;
  diag_2: string | null;
  diag_3: string | null;
  number_diagnoses: number;
  /** "NotMeasured" | "Norm" | ">200" | ">300" */
  max_glu_serum: string;
  /** "NotMeasured" | "Norm" | ">7" | ">8" */
  a1c_result: string;
  /** Only active drugs, e.g. {"insulin": "Up", "metformin": "Steady"} */
  medications: Record<string, MedStatus>;
  med_change: boolean;
  diabetes_med: boolean;
}

export type EncounterStatus = 'inpatient' | 'discharged';
export type Cohort = 'active' | 'historical';
export type EncounterOutcome = 'unknown' | 'readmitted_30d' | 'not_readmitted';
export type RiskReviewStatus = 'not_required' | 'pending' | 'confirmed' | 'overridden' | 'dismissed';
export type PatientSource = 'seed' | 'manual' | 'csv';

/** Compact risk block used in lists. */
export interface RiskBrief {
  assessment_id: number;
  probability: number;
  /** round(probability * 100) */
  risk_score: number;
  percentile: number;
  /** Tier from the model. */
  tier: RiskTier;
  /** Clinician override if any, otherwise `tier`. Use this for colouring and filters. */
  effective_tier: RiskTier;
  review_status: RiskReviewStatus;
}

export interface Patient {
  id: number;
  mrn: string;
  first_name: string;
  last_name: string;
  name: string;
  age: number;
  age_band: string;
  gender: string;
  race: string;
  preferred_language: Language;
  phone: string;
  email: string;
  /** Synthetic social screening flags (not model inputs). */
  lives_alone: boolean;
  has_caregiver: boolean;
  transport_barrier: boolean;
  source: PatientSource;
  created_at: ISODateTime;
}

export interface PatientListItem {
  patient_id: number;
  /** Current (most recent) encounter. */
  encounter_id: number;
  mrn: string;
  name: string;
  age: number;
  gender: string;
  department: string;
  cohort: Cohort;
  status: EncounterStatus;
  admit_date: ISODate;
  expected_discharge_date: ISODate | null;
  discharge_date: ISODate | null;
  length_of_stay: number;
  primary_diagnosis: string;
  primary_diagnosis_code: string | null;
  outcome: EncounterOutcome;
  risk: RiskBrief | null;
  coordinator: UserRef | null;
}

export interface Encounter {
  id: number;
  patient_id: number;
  cohort: Cohort;
  status: EncounterStatus;
  department: string;
  admit_date: ISODate;
  expected_discharge_date: ISODate | null;
  discharge_date: ISODate | null;
  length_of_stay: number;
  /** Last day of the 30-day follow-up window; null while inpatient. */
  followup_window_ends: ISODate | null;
  days_since_discharge: number | null;
  admission_type: string;
  admission_source: string;
  discharge_disposition: string;
  payer: string;
  medical_specialty: string;
  outcome: EncounterOutcome;
  outcome_source: 'dataset' | 'manual' | null;
  readmitted_at: ISODate | null;
  coordinator: UserRef | null;
  clinician: UserRef | null;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface EncounterSummary {
  encounter_id: number;
  cohort: Cohort;
  status: EncounterStatus;
  department: string;
  admit_date: ISODate;
  discharge_date: ISODate | null;
  length_of_stay: number;
  primary_diagnosis: string;
  outcome: EncounterOutcome;
  risk: RiskBrief | null;
}

export interface Diagnosis {
  /** 1 = primary */
  position: number;
  code: string;
  description: string;
  group: string;
}

export interface MedicationItem {
  name: string;
  drug_class: string;
  status: MedStatus;
  /** "dose increased" | "dose decreased" | "continued, no change" */
  change_text: string;
}

export type ReviewTargetType = 'risk_flag' | 'plan' | 'discharge_summary';

export interface PendingReviewRef {
  target_type: ReviewTargetType;
  target_id: number;
  label: string;
  created_at: ISODateTime;
}

export interface PatientDetail {
  patient: Patient;
  current_encounter_id: number;
  encounters: EncounterSummary[];
}

/** Everything the Patient 360 screen needs in one call. */
export interface EncounterDetail {
  encounter: Encounter;
  patient: Patient;
  features: PatientFeatures;
  diagnoses: Diagnosis[];
  medications: MedicationItem[];
  /** Derived flags: lives_alone, no_caregiver, transport_barrier, non_english_speaker, polypharmacy,
   *  ama_discharge, elderly, frequent_admissions, frequent_ed, on_insulin, poor_glycemic_control,
   *  long_stay, discharged_home */
  flags: Record<string, boolean>;
  /** Current assessment with drivers; null only if the model is unavailable. */
  risk: RiskAssessment | null;
  /** Newest plan version (may be awaiting review). */
  plan: InterventionPlan | null;
  /** Id of the plan in force (approved/modified); may differ from `plan.id`. */
  active_plan_id: number | null;
  tasks: FollowupTask[];
  reminders: Reminder[];
  /** Current version per language. */
  discharge_summaries: DischargeSummary[];
  latest_agent_run: AgentRunSummary | null;
  pending_reviews: PendingReviewRef[];
  other_encounters: EncounterSummary[];
}

export interface PatientCreate {
  first_name?: string;
  last_name?: string;
  /** Required. `features.age_band` is derived from it. */
  age: number;
  /** Required. Copied to `features.gender`. */
  gender: string;
  race?: string;
  preferred_language?: Language;
  phone?: string;
  email?: string;
  lives_alone?: boolean;
  has_caregiver?: boolean;
  transport_barrier?: boolean;
  /** Derived from specialty and primary diagnosis when omitted. */
  department?: string;
  /** Default "inpatient". */
  status?: EncounterStatus;
  /** Default: today - time_in_hospital. */
  admit_date?: ISODate;
  expected_discharge_date?: ISODate;
  discharge_date?: ISODate;
  coordinator_id?: number | null;
  /** Any subset; missing keys take the defaults from `ReferenceData.feature_schema`. */
  features: Partial<PatientFeatures>;
}

export interface EncounterUpdate {
  features?: Partial<PatientFeatures>;
  coordinator_id?: number | null;
  clinician_id?: number | null;
  expected_discharge_date?: ISODate | null;
  department?: string;
  patient?: Partial<Pick<Patient,
    'first_name' | 'last_name' | 'preferred_language' | 'phone' | 'email' |
    'lives_alone' | 'has_caregiver' | 'transport_barrier'>>;
}

export interface DischargeRequest {
  /** Default today. */
  discharge_date?: ISODate;
  discharge_disposition_id?: number;
}

export interface OutcomeRequest {
  outcome: Exclude<EncounterOutcome, 'unknown'>;
  readmitted_at?: ISODate;
  notes?: string;
}

export interface CsvRowError {
  /** 1-based data row number (header is row 0). */
  row: number;
  message: string;
}

export interface CsvUploadResult {
  filename: string;
  rows_received: number;
  created: number;
  failed: number;
  errors: CsvRowError[];
  encounter_ids: number[];
  tier_counts: Record<RiskTier, number>;
  /** First 50 created patients for the result table. */
  preview: PatientListItem[];
}

export interface TimelineEvent {
  id: number;
  at: ISODateTime;
  /** Audit action, e.g. "plan.reviewed". */
  action: string;
  title: string;
  description: string;
  actor_name: string;
  actor_role: string;
  entity_type: string;
  entity_id: number | null;
}
```

Example `POST /api/patients`:

```json
{
  "first_name": "Asha", "last_name": "Kulkarni", "age": 74, "gender": "Female",
  "preferred_language": "mr", "lives_alone": true,
  "features": {
    "time_in_hospital": 7, "admission_type_id": 1, "admission_source_id": 7, "discharge_disposition_id": 1,
    "num_lab_procedures": 58, "num_procedures": 1, "num_medications": 21,
    "number_inpatient": 3, "number_emergency": 2, "number_outpatient": 0,
    "diag_1": "428", "diag_2": "250.02", "diag_3": "585", "number_diagnoses": 9,
    "a1c_result": ">8", "medications": { "insulin": "Up", "metformin": "Steady" },
    "med_change": true, "diabetes_med": true
  }
}
```

Example `PatientListItem`:

```json
{
  "patient_id": 6204, "encounter_id": 6241, "mrn": "MRN-0042187", "name": "Asha Kulkarni", "age": 74, "gender": "Female",
  "department": "Cardiology", "cohort": "active", "status": "inpatient",
  "admit_date": "2026-11-22", "expected_discharge_date": "2026-11-29", "discharge_date": null, "length_of_stay": 7,
  "primary_diagnosis": "Heart failure", "primary_diagnosis_code": "428", "outcome": "unknown",
  "risk": { "assessment_id": 6502, "probability": 0.0, "risk_score": 0, "percentile": 0.0, "tier": "critical", "effective_tier": "critical", "review_status": "pending" },
  "coordinator": { "id": 6, "name": "Priya Nair", "role": "coordinator", "initials": "PN" }
}
```

---

## 4. Risk assessment, what-if, model card

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/encounters/{encounter_id}/risk` | | `RiskAssessment` (current) |
| GET | `/api/encounters/{encounter_id}/risk/history` | | `RiskAssessment[]` newest first |
| POST | `/api/risk/what-if` | `WhatIfRequest` | `WhatIfResponse` (nothing is persisted) |
| POST | `/api/risk/score` | `{ "features": Partial<PatientFeatures> }` | `RiskPrediction` (ad-hoc scoring, nothing persisted) |
| GET | `/api/model/card` | | `ModelCard` |

`WhatIfRequest`: give `encounter_id` (baseline = stored features) or `features` (ad-hoc baseline), plus `overrides` (the changed keys). `medications` in `overrides` replaces the whole medication map.

```ts
// ---- 4. Risk -----------------------------------------------------------------

export type DriverDirection = 'increases' | 'decreases';
export type DriverCategory =
  | 'utilization' | 'clinical' | 'medication' | 'lab' | 'demographic' | 'discharge' | 'admission';

export interface RiskDriver {
  /** 1 = largest absolute contribution */
  rank: number;
  /** Closed vocabulary, see INTERNAL_INTERFACES (e.g. "number_inpatient", "primary_diagnosis"). */
  feature: string;
  label: string;
  /** Display value, e.g. "3 in the past year" */
  value: string;
  /** Signed, log-odds relative to the average patient. */
  contribution: number;
  /** Share of total absolute contribution, 0..100. Use for bar widths. */
  contribution_pct: number;
  direction: DriverDirection;
  category: DriverCategory;
  modifiable: boolean;
  /** One plain-English sentence. */
  explanation: string;
}

export interface RiskPrediction {
  probability: number;
  risk_score: number;
  percentile: number;
  tier: RiskTier;
  baseline_probability: number;
  model_version: string;
  drivers: RiskDriver[];
}

export type RiskTrigger = 'seed' | 'ingest' | 'rescore' | 'feature_update';

export interface RiskAssessment extends RiskPrediction {
  id: number;
  encounter_id: number;
  effective_tier: RiskTier;
  review_required: boolean;
  review_status: RiskReviewStatus;
  override_tier: RiskTier | null;
  reviewed_by: UserRef | null;
  reviewed_at: ISODateTime | null;
  review_notes: string | null;
  trigger: RiskTrigger;
  is_current: boolean;
  created_at: ISODateTime;
}

export interface WhatIfRequest {
  encounter_id?: number;
  features?: Partial<PatientFeatures>;
  overrides: Partial<PatientFeatures>;
}

export interface WhatIfChange {
  feature: string;
  label: string;
  before: string;
  after: string;
}

export interface WhatIfResponse {
  baseline: RiskPrediction;
  scenario: RiskPrediction;
  /** scenario - baseline; negative is an improvement. */
  delta_probability: number;
  relative_change_pct: number;
  tier_changed: boolean;
  changes: WhatIfChange[];
  scenario_features: PatientFeatures;
}

export interface CurvePoint {
  x: number;
  y: number;
  threshold?: number;
}

export interface CalibrationBin {
  bin_lower: number;
  bin_upper: number;
  mean_predicted: number;
  observed_rate: number;
  count: number;
}

export interface ConfusionAtThreshold {
  label: string;
  threshold: number;
  tp: number;
  fp: number;
  tn: number;
  fn: number;
  precision: number;
  recall: number;
  specificity: number;
  f1: number;
  flagged_pct: number;
}

export interface GlobalImportance {
  feature: string;
  label: string;
  importance: number;
  importance_pct: number;
  category: DriverCategory;
}

export interface FairnessSlice {
  attribute: 'gender' | 'race' | 'age_group' | 'payer';
  group: string;
  n: number;
  prevalence: number;
  mean_predicted: number;
  roc_auc: number | null;
  flagged_pct: number;
  recall: number | null;
  precision: number | null;
}

export interface TierSummary {
  tier: RiskTier;
  min_probability: number;
  max_probability: number | null;
  share_pct: number;
  observed_rate: number;
  lift: number;
}

export interface ModelBenchmark {
  name: string;
  roc_auc: number;
  pr_auc: number;
  brier: number;
  deployed: boolean;
}

export interface ModelMetrics {
  roc_auc: number;
  pr_auc: number;
  brier: number;
  log_loss: number;
  prevalence: number;
  n_test: number;
}

export interface ModelDatasetInfo {
  name: string;
  source_url: string;
  n_encounters_raw: number;
  n_encounters_used: number;
  n_patients: number;
  n_train: number;
  n_validation: number;
  n_test: number;
  exclusions: string[];
  target: string;
  positive_rate: number;
  split: string;
}

export interface ScoreBin {
  bin_lower: number;
  bin_upper: number;
  count: number;
  readmitted: number;
}

/** All numbers are computed from the held-out test split by the training script. */
export interface ModelCard {
  model_version: string;
  algorithm: string;
  explanation_method: string;
  trained_at: ISODateTime;
  dataset: ModelDatasetInfo;
  features: FeatureSpec[];
  thresholds: TierThresholds;
  tier_policy: string;
  tiers: TierSummary[];
  metrics: ModelMetrics;
  /** x = false positive rate, y = true positive rate */
  roc_curve: CurvePoint[];
  /** x = recall, y = precision */
  pr_curve: CurvePoint[];
  calibration: CalibrationBin[];
  confusion: ConfusionAtThreshold[];
  global_importance: GlobalImportance[];
  fairness: FairnessSlice[];
  benchmarks: ModelBenchmark[];
  score_distribution: ScoreBin[];
  intended_use: string;
  limitations: string[];
}
```

Example `RiskAssessment` (numbers illustrative):

```json
{
  "id": 6502, "encounter_id": 6241, "probability": 0.41, "risk_score": 41, "percentile": 98.7, "tier": "critical",
  "baseline_probability": 0.112, "model_version": "readmit-lr-2026.11.28",
  "drivers": [
    { "rank": 1, "feature": "number_inpatient", "label": "Prior inpatient admissions", "value": "3 in the past year",
      "contribution": 0.92, "contribution_pct": 38.5, "direction": "increases", "category": "utilization", "modifiable": false,
      "explanation": "Three hospital admissions in the past year is the strongest signal of another readmission." },
    { "rank": 2, "feature": "discharge_disposition", "label": "Discharge destination", "value": "Discharged to home",
      "contribution": -0.11, "contribution_pct": 4.6, "direction": "decreases", "category": "discharge", "modifiable": true,
      "explanation": "Going home without additional services is associated with slightly lower risk than a facility transfer." }
  ],
  "effective_tier": "critical", "review_required": true, "review_status": "pending", "override_tier": null,
  "reviewed_by": null, "reviewed_at": null, "review_notes": null,
  "trigger": "ingest", "is_current": true, "created_at": "2026-11-28T09:31:02Z"
}
```

Example `POST /api/risk/what-if`:

```json
{ "encounter_id": 6241, "overrides": { "discharge_disposition_id": 6, "num_medications": 12, "medications": { "insulin": "Steady", "metformin": "Steady" }, "med_change": false } }
```

---

## 5. Worklist

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/worklist` | query below | `WorklistResponse` |
| POST | `/api/worklist/assign` | `AssignRequest` | `AssignResponse` |
| GET | `/api/worklist/export` | same filters as `/worklist`, no paging | `text/csv` attachment `worklist.csv` |

The worklist contains **active** encounters: inpatients, and discharged patients inside the 30-day window whose outcome is still `unknown`. Query: `tier?` (multi, `effective_tier`), `department?` (multi), `stage?` = `pre_discharge` | `post_discharge`, `coordinator_id?` (number, `none`, or `me`), `review?` = `pending` | `reviewed`, `plan_status?` (multi), `overdue_only?` = `true`, `q?`, `sort?` = `priority` (default) | `risk` | `discharge_date` | `name` | `next_task_due`, `order?`, `page?`, `page_size?`. `summary` is computed over the whole filtered set, not the page.

```ts
// ---- 5. Worklist ---------------------------------------------------------------

export type WorklistStage = 'pre_discharge' | 'post_discharge';

export interface DriverBrief {
  feature: string;
  label: string;
  value: string;
  direction: DriverDirection;
  contribution_pct: number;
}

export interface InterventionBrief {
  id: number;
  type: string;
  title: string;
  priority: InterventionPriority;
  status: InterventionStatus;
  owner_role: OwnerRole;
}

export interface WorklistItem {
  encounter_id: number;
  patient_id: number;
  mrn: string;
  name: string;
  age: number;
  gender: string;
  department: string;
  stage: WorklistStage;
  status: EncounterStatus;
  admit_date: ISODate;
  expected_discharge_date: ISODate | null;
  discharge_date: ISODate | null;
  /** Negative or zero when discharge is due/overdue; null after discharge. */
  days_to_discharge: number | null;
  days_since_discharge: number | null;
  followup_window_ends: ISODate | null;
  primary_diagnosis: string;
  risk: RiskBrief;
  /** Top 3 drivers that increase risk. */
  top_drivers: DriverBrief[];
  /** Up to 4 interventions from the newest plan, highest priority first. */
  suggested_interventions: InterventionBrief[];
  plan_id: number | null;
  plan_status: PlanStatus | null;
  plan_source: PlanSource | null;
  /** Number of items awaiting clinician review (risk flag, plan, summaries). */
  pending_reviews: number;
  open_tasks: number;
  overdue_tasks: number;
  next_task_due: ISODateTime | null;
  coordinator: UserRef | null;
  /** 0..100, see ARCHITECTURE section 6. */
  priority_score: number;
  priority_reasons: string[];
}

export interface WorklistSummary {
  total: number;
  by_tier: Record<RiskTier, number>;
  pre_discharge: number;
  post_discharge: number;
  pending_review: number;
  unassigned: number;
  overdue_tasks: number;
}

export interface WorklistResponse extends Paginated<WorklistItem> {
  summary: WorklistSummary;
}

export interface AssignRequest {
  encounter_ids: number[];
  /** null = unassign */
  coordinator_id: number | null;
}

export interface AssignResponse {
  updated: number;
  coordinator: UserRef | null;
}
```

Example `WorklistItem`:

```json
{
  "encounter_id": 6241, "patient_id": 6204, "mrn": "MRN-0042187", "name": "Asha Kulkarni", "age": 74, "gender": "Female",
  "department": "Cardiology", "stage": "pre_discharge", "status": "inpatient",
  "admit_date": "2026-11-22", "expected_discharge_date": "2026-11-29", "discharge_date": null,
  "days_to_discharge": 1, "days_since_discharge": null, "followup_window_ends": null,
  "primary_diagnosis": "Heart failure",
  "risk": { "assessment_id": 6502, "probability": 0.41, "risk_score": 41, "percentile": 98.7, "tier": "critical", "effective_tier": "critical", "review_status": "pending" },
  "top_drivers": [ { "feature": "number_inpatient", "label": "Prior inpatient admissions", "value": "3 in the past year", "direction": "increases", "contribution_pct": 38.5 } ],
  "suggested_interventions": [ { "id": 9011, "type": "home_visit", "title": "Nurse home visit within 72 hours", "priority": "urgent", "status": "proposed", "owner_role": "nurse" } ],
  "plan_id": 3310, "plan_status": "pending_review", "plan_source": "rules",
  "pending_reviews": 2, "open_tasks": 0, "overdue_tasks": 0, "next_task_due": null,
  "coordinator": null, "priority_score": 92,
  "priority_reasons": ["Risk in the top 2% of patients", "Discharge expected within 24 hours", "Awaiting clinician review", "No coordinator assigned"]
}
```

---

## 6. Intervention plans and interventions

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/interventions/catalog` | | `InterventionCatalogItem[]` |
| GET | `/api/encounters/{encounter_id}/plans` | | `InterventionPlan[]` newest version first |
| GET | `/api/plans/{plan_id}` | | `InterventionPlan` |
| POST | `/api/encounters/{encounter_id}/plans/regenerate` | none | `201` `InterventionPlan` (new rules-based version; previous unreviewed version becomes `superseded`). For an agent-generated plan use section 11. |
| POST | `/api/plans/{plan_id}/interventions` | `InterventionCreate` | `201` `Intervention` |
| GET | `/api/interventions` | `encounter_id?`, `status?` (multi), `type?` (multi), `owner_role?`, `assigned_to?`, `page?`, `page_size?` | `Paginated<InterventionListItem>` |
| PATCH | `/api/interventions/{intervention_id}` | `InterventionUpdate` | `Intervention` |
| DELETE | `/api/interventions/{intervention_id}` | | `204`. Only while the plan is `draft` / `pending_review`; on an active plan returns `409` (use `PATCH status=cancelled`). |

State rules are in ARCHITECTURE section 7.2. `POST .../interventions` on an active plan creates the intervention as `approved` and creates its follow-up tasks.

```ts
// ---- 6. Plans and interventions ------------------------------------------------

export type PlanStatus = 'draft' | 'pending_review' | 'approved' | 'modified' | 'rejected' | 'superseded';
export type PlanSource = 'rules' | 'agents' | 'manual';
export type InterventionStatus = 'proposed' | 'approved' | 'in_progress' | 'completed' | 'cancelled' | 'rejected';
export type InterventionPriority = 'urgent' | 'high' | 'routine';
export type InterventionSource = 'rules' | 'agent' | 'clinician';

/** A retrieved knowledge-base passage. Referenced in text as [C1], [C2]... */
export interface Citation {
  id: string;
  doc_id: string;
  doc_title: string;
  section: string;
  chunk_id: string;
  snippet: string;
  score: number;
}

export interface Intervention {
  id: number;
  plan_id: number;
  encounter_id: number;
  /** Catalog key or "custom". */
  type: string;
  title: string;
  description: string;
  /** May contain [C#] markers resolved against `citations`. */
  rationale: string;
  priority: InterventionPriority;
  owner_role: OwnerRole;
  /** Relative to discharge; 0 = before discharge. */
  due_in_days: number;
  due_date: ISODate | null;
  /** Driver feature keys and/or context flags this intervention addresses. */
  linked_drivers: string[];
  citations: Citation[];
  source: InterventionSource;
  status: InterventionStatus;
  assigned_to: UserRef | null;
  completed_at: ISODateTime | null;
  outcome_notes: string | null;
  tasks_total: number;
  tasks_completed: number;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface InterventionListItem extends Intervention {
  patient_id: number;
  patient_name: string;
  mrn: string;
  department: string;
  effective_tier: RiskTier;
}

export interface CriticFinding {
  severity: 'info' | 'warning' | 'blocker';
  category: 'safety' | 'completeness' | 'grounding' | 'consistency' | 'readability' | 'policy';
  message: string;
  recommendation: string;
}

export interface CriticReport {
  verdict: 'pass' | 'pass_with_warnings' | 'needs_revision';
  summary: string;
  findings: CriticFinding[];
  checks_run: string[];
  revised: boolean;
}

export interface MedicationFinding {
  severity: 'info' | 'caution' | 'warning';
  medication: string;
  issue: string;
  recommendation: string;
  citations: Citation[];
}

export interface MedicationReview {
  summary: string;
  findings: MedicationFinding[];
  reconciliation_required: boolean;
}

export interface InterventionPlan {
  id: number;
  encounter_id: number;
  assessment_id: number;
  version: number;
  /** Newest version for the encounter. */
  is_current: boolean;
  /** status is approved or modified and not superseded: the plan in force. */
  is_active: boolean;
  source: PlanSource;
  status: PlanStatus;
  review_required: boolean;
  summary: string;
  /** Markdown, may contain [C#] markers. */
  rationale: string;
  /** Markdown. Present for agent plans, null for rules plans. */
  risk_narrative: string | null;
  goals: string[];
  interventions: Intervention[];
  citations: Citation[];
  critic: CriticReport | null;
  medication_review: MedicationReview | null;
  agent_run_id: number | null;
  mode: LlmMode;
  model: string | null;
  created_by: UserRef | null;
  created_at: ISODateTime;
  reviewed_by: UserRef | null;
  reviewed_at: ISODateTime | null;
  review_notes: string | null;
}

export interface InterventionCreate {
  /** Catalog key or "custom". Catalog defaults fill the omitted fields. */
  type: string;
  title?: string;
  description?: string;
  rationale?: string;
  priority?: InterventionPriority;
  owner_role?: OwnerRole;
  due_in_days?: number;
  assigned_to?: number | null;
}

export interface InterventionUpdate {
  title?: string;
  description?: string;
  rationale?: string;
  priority?: InterventionPriority;
  owner_role?: OwnerRole;
  due_in_days?: number;
  assigned_to?: number | null;
  /** Allowed manual transitions: approved->in_progress|completed|cancelled, in_progress->completed|cancelled. */
  status?: InterventionStatus;
  outcome_notes?: string;
}
```

Example `InterventionPlan` (rules source, shortened):

```json
{
  "id": 3310, "encounter_id": 6241, "assessment_id": 6502, "version": 1, "is_current": true, "is_active": false,
  "source": "rules", "status": "pending_review", "review_required": true,
  "summary": "Critical readmission risk driven by three prior admissions, a recent insulin increase and 21 medications. Recommend intensive transitional care.",
  "rationale": "Frequent prior admissions call for a structured call series and an early home visit [C1]. The insulin dose increase and polypharmacy call for pharmacist reconciliation before discharge [C2].",
  "risk_narrative": null,
  "goals": ["No unplanned readmission within 30 days", "Medication list reconciled before discharge", "First contact within 48 hours of discharge"],
  "interventions": [
    {
      "id": 9011, "plan_id": 3310, "encounter_id": 6241, "type": "home_visit", "title": "Nurse home visit within 72 hours",
      "description": "Transitional-care nurse visit at home: vitals, weight, medication check, safety assessment.",
      "rationale": "Lives alone and has had three admissions in the past year [C1].",
      "priority": "urgent", "owner_role": "nurse", "due_in_days": 3, "due_date": "2026-12-02",
      "linked_drivers": ["number_inpatient", "lives_alone"],
      "citations": [ { "id": "C1", "doc_id": "home-visit-criteria", "doc_title": "Home Visit Criteria", "section": "Who should receive a home visit", "chunk_id": "home-visit-criteria#2", "snippet": "Offer a home visit within 72 hours to patients with two or more admissions in the previous 12 months who live alone...", "score": 0.83 } ],
      "source": "rules", "status": "proposed", "assigned_to": null, "completed_at": null, "outcome_notes": null,
      "tasks_total": 0, "tasks_completed": 0, "created_at": "2026-11-28T09:31:02Z", "updated_at": "2026-11-28T09:31:02Z"
    }
  ],
  "citations": [],
  "critic": null, "medication_review": null, "agent_run_id": null, "mode": "offline", "model": null,
  "created_by": null, "created_at": "2026-11-28T09:31:02Z", "reviewed_by": null, "reviewed_at": null, "review_notes": null
}
```

`InterventionPlan.citations` is the de-duplicated union of the intervention citations plus those used in `rationale` (elided as `[]` in the example for brevity; in real responses it is populated).

---

## 7. Clinician review

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/reviews/queue` | `status?` = `pending` (default) \| `all`, `tier?` (multi), `department?` (multi), `target_type?` (multi), `q?`, `sort?` = `priority` (default) \| `waiting`, `page?`, `page_size?` | `Paginated<ReviewQueueItem>` |
| GET | `/api/reviews/stats` | | `ReviewStats` |
| POST | `/api/reviews` | `ReviewDecisionRequest` | `201` `ReviewDecisionResponse` |
| GET | `/api/reviews` | `encounter_id?`, `reviewer_id?`, `target_type?`, `decision?`, `page?`, `page_size?` | `Paginated<Review>` newest first (history) |

One queue item per encounter that has at least one pending target (with `status=all`: every active encounter that has ever needed review). The queue item carries everything the reviewer needs, so the review screen makes no further calls.

Decision rules (`409 conflict` when violated, `403 forbidden` for the wrong role, `422` for missing required fields):

| `target_type` | `approve` | `modify` | `reject` |
|---|---|---|---|
| `risk_flag` (target = `risk_assessments.id`, must be current) | status `confirmed` | requires `modifications.override_tier`; status `overridden` | requires `notes`; status `dismissed`; `effective_tier` = `modifications.override_tier` or `moderate` |
| `plan` (target = plan id, status `draft` or `pending_review`) | status `approved`, tasks created | requires `modifications.interventions` (the full final list; existing items carry `id`, items without `id` are added, omitted items become `rejected`); optional `modifications.summary`; status `modified`, tasks created | requires `notes`; status `rejected` |
| `discharge_summary` (target = summary id, status `draft`) | status `approved` | optional `modifications.title`, `greeting`, `sections`, `medications`; status `approved`, `edited = true` | requires `notes`; status `rejected` |

```ts
// ---- 7. Reviews ----------------------------------------------------------------

export type ReviewDecision = 'approve' | 'modify' | 'reject';

export interface PlanInterventionEdit {
  /** Existing intervention id; omit to add a new one. */
  id?: number;
  type: string;
  title?: string;
  description?: string;
  rationale?: string;
  priority?: InterventionPriority;
  owner_role?: OwnerRole;
  due_in_days?: number;
  assigned_to?: number | null;
}

export interface ReviewModifications {
  /** risk_flag */
  override_tier?: RiskTier;
  /** plan */
  interventions?: PlanInterventionEdit[];
  summary?: string;
  /** discharge_summary */
  title?: string;
  greeting?: string;
  sections?: SummarySection[];
  medications?: SummaryMedication[];
}

export interface ReviewDecisionRequest {
  target_type: ReviewTargetType;
  target_id: number;
  decision: ReviewDecision;
  notes?: string;
  modifications?: ReviewModifications;
}

export interface Review {
  id: number;
  encounter_id: number;
  patient_id: number;
  patient_name: string;
  mrn: string;
  target_type: ReviewTargetType;
  target_id: number;
  decision: ReviewDecision;
  notes: string | null;
  modifications: ReviewModifications | null;
  reviewer: UserRef;
  tier_at_review: RiskTier;
  created_at: ISODateTime;
}

export interface ReviewDecisionResponse {
  review: Review;
  encounter_id: number;
  /** New status of the reviewed target (RiskReviewStatus | PlanStatus | SummaryStatus). */
  new_status: string;
  effective_tier: RiskTier;
  created_task_ids: number[];
  cancelled_task_ids: number[];
  /** Targets still pending for this encounter. */
  remaining_pending: PendingReviewRef[];
}

export interface ReviewQueueItem {
  encounter_id: number;
  patient: Patient;
  encounter: Encounter;
  diagnoses: Diagnosis[];
  medications: MedicationItem[];
  flags: Record<string, boolean>;
  risk: RiskAssessment;
  /** Newest plan version (null if none). */
  plan: InterventionPlan | null;
  /** Summaries in status draft. */
  discharge_summaries: DischargeSummary[];
  pending: PendingReviewRef[];
  /** Earliest pending item. Null when nothing is pending (status=all). */
  waiting_since: ISODateTime | null;
  waiting_hours: number | null;
  priority_score: number;
  /** Most recent decisions for this encounter, newest first (max 5). */
  recent_reviews: Review[];
  /** False when the current user's role may not review this item. */
  can_review: boolean;
}

export interface ReviewStats {
  pending_total: number;
  pending_risk_flags: number;
  pending_plans: number;
  pending_summaries: number;
  pending_by_tier: Record<RiskTier, number>;
  reviewed_today: number;
  approved_7d: number;
  modified_7d: number;
  rejected_7d: number;
  median_turnaround_hours: number | null;
  oldest_pending_hours: number | null;
}
```

Example `POST /api/reviews` (modify a plan):

```json
{
  "target_type": "plan", "target_id": 3310, "decision": "modify",
  "notes": "Daughter stays with her for two weeks: replace home visit with a call series.",
  "modifications": { "interventions": [
    { "id": 9012, "type": "medication_reconciliation" },
    { "type": "followup_call_series", "priority": "high" }
  ] }
}
```

Response:

```json
{
  "review": { "id": 412, "encounter_id": 6241, "patient_id": 6204, "patient_name": "Asha Kulkarni", "mrn": "MRN-0042187",
    "target_type": "plan", "target_id": 3310, "decision": "modify",
    "notes": "Daughter stays with her for two weeks: replace home visit with a call series.",
    "modifications": { "interventions": [ { "id": 9012, "type": "medication_reconciliation" }, { "type": "followup_call_series", "priority": "high" } ] },
    "reviewer": { "id": 1, "name": "Dr. Meera Iyer", "role": "clinician", "initials": "MI" },
    "tier_at_review": "critical", "created_at": "2026-11-28T10:02:00Z" },
  "encounter_id": 6241, "new_status": "modified", "effective_tier": "critical",
  "created_task_ids": [20411, 20412, 20413, 20414, 20415], "cancelled_task_ids": [],
  "remaining_pending": [ { "target_type": "risk_flag", "target_id": 6502, "label": "Critical risk flag", "created_at": "2026-11-28T09:31:02Z" } ]
}
```

---

## 8. Follow-up tasks

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/followups` | query below | `FollowupListResponse` |
| GET | `/api/followups/summary` | `assigned_to?` | `FollowupSummary` |
| POST | `/api/followups` | `FollowupCreate` | `201` `FollowupTask` |
| GET | `/api/followups/{task_id}` | | `FollowupTask` |
| PATCH | `/api/followups/{task_id}` | `FollowupUpdate` | `FollowupTask` |

Query: `status?` (multi), `overdue?` = `true`, `due?` = `today` | `week` | `overdue`, `assigned_to?` (number, `none`, `me`), `owner_role?`, `encounter_id?`, `type?` (multi), `tier?` (multi), `department?` (multi), `due_from?`, `due_to?` (dates), `q?`, `sort?` = `due_at` (default, ascending) | `tier` | `status`, `order?`, `page?`, `page_size?`.

`PATCH` rules (ARCHITECTURE 7.4): `status = completed` requires `outcome`. `outcome = no_answer` keeps the task `pending`, increments `attempts`, pushes `due_at` one day (third attempt sets `missed`). `outcome = readmitted` also records the encounter outcome. `outcome = escalated_to_clinician` creates a `custom` task for the attending clinician due today.

```ts
// ---- 8. Follow-up tasks --------------------------------------------------------

export type TaskStatus = 'pending' | 'in_progress' | 'completed' | 'missed' | 'cancelled';
export type TaskOutcome =
  | 'reached_stable'
  | 'reached_issue_resolved'
  | 'escalated_to_clinician'
  | 'no_answer'
  | 'declined'
  | 'readmitted'
  | 'appointment_booked'
  | 'completed_other';

export interface FollowupTask {
  id: number;
  encounter_id: number;
  patient_id: number;
  patient_name: string;
  mrn: string;
  phone: string;
  department: string;
  effective_tier: RiskTier;
  intervention_id: number | null;
  /** Catalog key or "custom". */
  type: string;
  title: string;
  description: string;
  channel: TaskChannel;
  owner_role: OwnerRole;
  assigned_to: UserRef | null;
  due_at: ISODateTime;
  status: TaskStatus;
  /** Computed: open and past due. */
  is_overdue: boolean;
  days_overdue: number;
  outcome: TaskOutcome | null;
  outcome_notes: string | null;
  notes: string | null;
  attempts: number;
  completed_at: ISODateTime | null;
  completed_by: UserRef | null;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface FollowupSummary {
  open: number;
  overdue: number;
  due_today: number;
  due_this_week: number;
  completed_7d: number;
  missed_7d: number;
  /** completed / (completed + missed) over the last 30 days; null if no data. */
  completion_rate_30d: number | null;
  by_status: Record<TaskStatus, number>;
  by_outcome: Record<TaskOutcome, number>;
}

export interface FollowupListResponse extends Paginated<FollowupTask> {
  summary: FollowupSummary;
}

export interface FollowupCreate {
  encounter_id: number;
  intervention_id?: number | null;
  /** Default "custom". */
  type?: string;
  title: string;
  description?: string;
  channel?: TaskChannel;
  owner_role?: OwnerRole;
  assigned_to?: number | null;
  due_at: ISODateTime;
  notes?: string;
}

export interface FollowupUpdate {
  status?: TaskStatus;
  outcome?: TaskOutcome;
  outcome_notes?: string;
  notes?: string;
  due_at?: ISODateTime;
  assigned_to?: number | null;
  title?: string;
  description?: string;
}
```

Example `PATCH /api/followups/20411`:

```json
{ "status": "completed", "outcome": "reached_stable", "outcome_notes": "Weight stable, all medications collected, cardiology visit confirmed for 4 Dec." }
```

---

## 9. Reminders (simulated messaging)

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/reminders` | `encounter_id?`, `status?` (multi), `channel?` (multi), `purpose?`, `language?`, `auto_generated?`, `q?`, `page?`, `page_size?` | `Paginated<Reminder>` newest first |
| POST | `/api/reminders/generate` | `ReminderGenerateRequest` | `201` `Reminder` in status `draft` |
| GET | `/api/reminders/{reminder_id}` | | `Reminder` |
| PATCH | `/api/reminders/{reminder_id}` | `ReminderUpdate` | `Reminder` (`409` once sent) |
| POST | `/api/reminders/{reminder_id}/send` | none | `Reminder` with `status = sent` (simulated delivery, audited) |
| POST | `/api/reminders/run-due` | `{ "within_hours"?: number }` (default 48) | `RunDueResponse`: creates **draft** reminders for open tasks due within the window that have no reminder yet |
| GET | `/api/reminders/stats` | | `ReminderStats` |

`language` defaults to the patient's `preferred_language`. `recipient` is the synthetic phone (sms, whatsapp) or email. Purpose `discharge_instructions` requires an approved discharge summary in that language (`409` otherwise). No message ever leaves the machine; the UI labels sends as "Simulated".

```ts
// ---- 9. Reminders ----------------------------------------------------------------

export type ReminderChannel = 'sms' | 'whatsapp' | 'email';
export type ReminderPurpose =
  | 'appointment_reminder'
  | 'medication_reminder'
  | 'followup_call_notice'
  | 'missed_followup'
  | 'wellness_check'
  | 'discharge_instructions';
export type ReminderStatus = 'draft' | 'scheduled' | 'sent' | 'failed' | 'cancelled';

export interface Reminder {
  id: number;
  encounter_id: number;
  patient_id: number;
  patient_name: string;
  mrn: string;
  task_id: number | null;
  task_title: string | null;
  channel: ReminderChannel;
  purpose: ReminderPurpose;
  language: Language;
  recipient: string;
  /** Email only. */
  subject: string | null;
  body: string;
  status: ReminderStatus;
  scheduled_for: ISODateTime | null;
  sent_at: ISODateTime | null;
  sent_by: UserRef | null;
  /** "simulated_delivered" | "simulated_failed" | null */
  delivery_status: string | null;
  provider_message_id: string | null;
  /** Created by run-due or by an agent run rather than by a user. */
  auto_generated: boolean;
  mode: LlmMode;
  model: string | null;
  created_by: UserRef | null;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface ReminderGenerateRequest {
  encounter_id: number;
  channel: ReminderChannel;
  purpose: ReminderPurpose;
  language?: Language;
  task_id?: number | null;
}

export interface ReminderUpdate {
  subject?: string | null;
  body?: string;
  /** Setting a time moves draft -> scheduled; null moves back to draft. */
  scheduled_for?: ISODateTime | null;
  /** Only "cancelled" is accepted. */
  status?: 'cancelled';
}

export interface RunDueResponse {
  generated: number;
  /** Tasks skipped because a reminder already exists. */
  skipped: number;
  reminders: Reminder[];
}

export interface ReminderStats {
  drafts: number;
  scheduled: number;
  sent_7d: number;
  sent_total: number;
  by_channel: Record<ReminderChannel, number>;
  by_language: Record<Language, number>;
}
```

Example `Reminder` (offline engine, Hindi SMS):

```json
{
  "id": 771, "encounter_id": 6241, "patient_id": 6204, "patient_name": "Asha Kulkarni", "mrn": "MRN-0042187",
  "task_id": 20412, "task_title": "Follow-up phone call (day 2)", "channel": "sms", "purpose": "followup_call_notice", "language": "hi",
  "recipient": "+91 98xxx 10421", "subject": null,
  "body": "नमस्ते आशा जी, CareBridge General Hospital से आपकी देखभाल टीम कल आपको फ़ोन करेगी। कोई परेशानी हो तो +91 20 5550 0100 पर कॉल करें।",
  "status": "draft", "scheduled_for": null, "sent_at": null, "sent_by": null, "delivery_status": null, "provider_message_id": null,
  "auto_generated": false, "mode": "offline", "model": null,
  "created_by": { "id": 6, "name": "Priya Nair", "role": "coordinator", "initials": "PN" },
  "created_at": "2026-11-28T10:05:00Z", "updated_at": "2026-11-28T10:05:00Z"
}
```

---

## 10. Discharge summaries

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/encounters/{encounter_id}/discharge-summary` | `language?`, `include_history?` = `true` | `DischargeSummary[]` (current version per language; all versions with `include_history`) |
| POST | `/api/encounters/{encounter_id}/discharge-summary` | `DischargeSummaryGenerateRequest` | `201` `DischargeSummary` in status `draft` (previous version in that language becomes `superseded`) |
| GET | `/api/discharge-summaries/{summary_id}` | | `DischargeSummary` |
| PATCH | `/api/discharge-summaries/{summary_id}` | `DischargeSummaryUpdate` | `DischargeSummary` (only while `draft`; sets `edited = true`; `plain_text` is rebuilt) |
| GET | `/api/discharge-summaries/{summary_id}/text` | | `text/plain; charset=utf-8` attachment, the printable patient document |

Approval goes through `POST /api/reviews` with `target_type = "discharge_summary"`.

```ts
// ---- 10. Discharge summaries -----------------------------------------------------

export type SummaryStatus = 'draft' | 'approved' | 'rejected' | 'superseded';
export type ReadingLevel = 'simple' | 'standard';
export type TranslationMethod = 'none' | 'llm' | 'template_phrasebook';
export type SummarySectionKey =
  | 'why_in_hospital'
  | 'what_we_did'
  | 'medications'
  | 'self_care'
  | 'warning_signs'
  | 'appointments'
  | 'contacts';

export interface SummarySection {
  key: SummarySectionKey;
  /** In the target language. */
  heading: string;
  body: string;
  items: string[];
}

export interface SummaryMedication {
  /** Drug name, kept in Latin script. */
  name: string;
  /** Target language: what changed and how to take it. Never contains a dose. */
  instruction: string;
  status: MedStatus;
}

export interface DischargeSummaryContent {
  language: Language;
  language_name: string;
  reading_level: ReadingLevel;
  title: string;
  greeting: string;
  /** Always the 7 section keys, in the order of SummarySectionKey. */
  sections: SummarySection[];
  medications: SummaryMedication[];
  warning_signs: string[];
  /** English clinical summary for the reviewing clinician. */
  clinician_summary: string;
  /** Whole patient document as printable plain text. */
  plain_text: string;
  citations: Citation[];
  mode: LlmMode;
  model: string | null;
  translation_method: TranslationMethod;
  disclaimer: string;
  generated_at: ISODateTime;
}

export interface DischargeSummary {
  id: number;
  encounter_id: number;
  language: Language;
  version: number;
  is_current: boolean;
  status: SummaryStatus;
  /** True once a human changed the generated text. */
  edited: boolean;
  content: DischargeSummaryContent;
  agent_run_id: number | null;
  created_by: UserRef | null;
  created_at: ISODateTime;
  reviewed_by: UserRef | null;
  reviewed_at: ISODateTime | null;
  review_notes: string | null;
}

export interface DischargeSummaryGenerateRequest {
  /** Default: patient's preferred language. */
  language?: Language;
  /** Default "simple". */
  reading_level?: ReadingLevel;
}

export interface DischargeSummaryUpdate {
  title?: string;
  greeting?: string;
  sections?: SummarySection[];
  medications?: SummaryMedication[];
}
```

Example `content` (English, offline, shortened):

```json
{
  "language": "en", "language_name": "English", "reading_level": "simple",
  "title": "Your going-home plan", "greeting": "Dear Asha,",
  "sections": [
    { "key": "why_in_hospital", "heading": "Why you were in hospital", "body": "You stayed with us for 7 days because your heart was not pumping as well as it should (heart failure). You also have diabetes and kidney disease.", "items": [] },
    { "key": "warning_signs", "heading": "Call us straight away if", "body": "", "items": ["You gain more than 1 kg in a day or 2 kg in a week", "You are more breathless than usual, or breathless lying flat", "You feel shaky, sweaty or confused (possible low blood sugar)"] }
  ],
  "medications": [ { "name": "insulin", "instruction": "Your insulin dose was increased in hospital. Take it exactly as written on your prescription and check your sugar as taught.", "status": "Up" } ],
  "warning_signs": ["You gain more than 1 kg in a day or 2 kg in a week"],
  "clinician_summary": "74F admitted via ED with heart failure (428), secondary T2DM (250.02) and CKD (585). LOS 7 days. Insulin up-titrated; metformin continued. Critical readmission risk.",
  "plain_text": "YOUR GOING-HOME PLAN\n...",
  "citations": [ { "id": "C1", "doc_id": "heart-failure-discharge", "doc_title": "Heart Failure Discharge Protocol", "section": "Daily weight and warning signs", "chunk_id": "heart-failure-discharge#4", "snippet": "Teach patients to weigh themselves every morning and to call if weight rises by more than 1 kg in a day...", "score": 0.79 } ],
  "mode": "offline", "model": null, "translation_method": "none",
  "disclaimer": "Draft prepared by the care team's assistant. It becomes final only after your doctor has reviewed it.",
  "generated_at": "2026-11-28T10:07:00Z"
}
```

(The example lists 2 of the 7 sections for brevity. Real responses always contain all 7.)

---

## 11. Multi-agent pipeline

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/agents` | | `AgentInfo[]` in pipeline order |
| POST | `/api/agents/runs` | `AgentRunRequest` | `202` `AgentRun` with `status = "running"` and `steps = []` (`409` if a run is already running for the encounter) |
| GET | `/api/agents/runs` | `encounter_id?`, `status?`, `page?`, `page_size?` | `Paginated<AgentRunSummary>` newest first |
| GET | `/api/agents/runs/{run_id}` | | `AgentRun` with all steps so far (poll fallback) |
| GET | `/api/agents/runs/{run_id}/stream` | | `text/event-stream` (below) |

When the run completes, the backend persists (as drafts, never active): a new plan version (`source = "agents"`, status by tier), a discharge summary in the requested language, the reminder drafts (`auto_generated = true`), and links them in `AgentRun.result`.

**SSE protocol.** Each message has an `event:` name and a JSON `data:` line. On connect, the server first replays everything already persisted for the run, then relays live events, then closes the stream after `run_completed` or `run_failed`. A comment line `: ping` is sent every 15 seconds. Connecting to a finished run replays all events and closes.

| `event` | `data` | When |
|---|---|---|
| `run_started` | `AgentRunSummary` | first event, always |
| `step_started` | `AgentStep` with `status = "running"` | an agent starts |
| `step_completed` | `AgentStep` with `status = "completed"` or `"skipped"` | an agent finishes |
| `step_failed` | `AgentStep` with `status = "failed"` and `error` | an agent fails (the run continues with offline fallback when possible) |
| `run_completed` | `AgentRun` (full, with steps and result) | last event on success |
| `run_failed` | `AgentRun` with `status = "failed"` and `error` | last event on failure |

Steps are identified by `index`; a `step_completed` replaces the `step_started` with the same `index`.

```ts
// ---- 11. Agents ------------------------------------------------------------------

export type AgentKey =
  | 'orchestrator'
  | 'risk_analyst'
  | 'evidence_retriever'
  | 'intervention_planner'
  | 'medication_safety'
  | 'discharge_writer'
  | 'followup_coordinator'
  | 'safety_critic';

export interface AgentInfo {
  key: AgentKey;
  name: string;
  role: string;
  description: string;
  tools: string[];
  order: number;
}

export interface ToolCall {
  name: string;
  args_summary: string;
  result_summary: string;
}

export interface TokenUsage {
  input_tokens: number;
  output_tokens: number;
}

export type AgentStepStatus = 'running' | 'completed' | 'failed' | 'skipped';

export interface AgentStep {
  /** 0-based position within the run. */
  index: number;
  agent: AgentKey;
  agent_name: string;
  role: string;
  status: AgentStepStatus;
  input_summary: string;
  /** Markdown; empty while running. */
  output_summary: string;
  /** Structured agent output; null while running. */
  output: Record<string, unknown> | null;
  citations: Citation[];
  tools_used: ToolCall[];
  /** Mode this step actually ran in. */
  mode: LlmMode;
  model: string | null;
  started_at: ISODateTime;
  completed_at: ISODateTime | null;
  duration_ms: number | null;
  /** Null in offline mode. */
  tokens: TokenUsage | null;
  error: string | null;
}

export type AgentRunStatus = 'queued' | 'running' | 'completed' | 'failed';

export interface ScheduleItem {
  intervention_type: string;
  title: string;
  owner_role: OwnerRole;
  due_in_days: number;
  channel: string;
}

export interface AgentRunResult {
  plan_id: number | null;
  discharge_summary_id: number | null;
  reminder_ids: number[];
  risk_narrative: string;
  plan_summary: string;
  intervention_count: number;
  medication_review: MedicationReview;
  followup_schedule: ScheduleItem[];
  critic: CriticReport;
  citations: Citation[];
}

export interface AgentRunSummary {
  id: number;
  encounter_id: number;
  patient_id: number;
  patient_name: string;
  mrn: string;
  status: AgentRunStatus;
  language: Language;
  /** "live" only if every LLM-capable step ran live. */
  mode: LlmMode;
  model: string | null;
  force_offline: boolean;
  critic_verdict: CriticReport['verdict'] | null;
  steps_completed: number;
  steps_total: number;
  started_by: UserRef | null;
  started_at: ISODateTime;
  completed_at: ISODateTime | null;
  duration_ms: number | null;
}

export interface AgentRun extends AgentRunSummary {
  steps: AgentStep[];
  /** Null until completed. */
  result: AgentRunResult | null;
  error: string | null;
  usage: { llm_calls: number; input_tokens: number; output_tokens: number };
}

export interface AgentRunRequest {
  encounter_id: number;
  /** Language of the discharge summary and reminders. Default: patient's preferred language. */
  language?: Language;
  /** Run the offline engine even if a key is configured. */
  force_offline?: boolean;
}

export type AgentStreamEvent =
  | { event: 'run_started'; data: AgentRunSummary }
  | { event: 'step_started'; data: AgentStep }
  | { event: 'step_completed'; data: AgentStep }
  | { event: 'step_failed'; data: AgentStep }
  | { event: 'run_completed'; data: AgentRun }
  | { event: 'run_failed'; data: AgentRun };
```

Example stream:

```
event: run_started
data: {"id":88,"encounter_id":6241,"patient_id":6204,"patient_name":"Asha Kulkarni","mrn":"MRN-0042187","status":"running","language":"hi","mode":"offline","model":null,"force_offline":false,"critic_verdict":null,"steps_completed":0,"steps_total":8,"started_by":{"id":1,"name":"Dr. Meera Iyer","role":"clinician","initials":"MI"},"started_at":"2026-11-28T10:10:00Z","completed_at":null,"duration_ms":null}

event: step_started
data: {"index":1,"agent":"risk_analyst","agent_name":"Risk Analyst","role":"Explains the risk score and its drivers","status":"running","input_summary":"Risk 41% (critical, 98.7th percentile) with 8 drivers","output_summary":"","output":null,"citations":[],"tools_used":[],"mode":"offline","model":null,"started_at":"2026-11-28T10:10:00Z","completed_at":null,"duration_ms":null,"tokens":null,"error":null}

event: step_completed
data: {"index":1,"agent":"risk_analyst","agent_name":"Risk Analyst","role":"Explains the risk score and its drivers","status":"completed","input_summary":"Risk 41% (critical, 98.7th percentile) with 8 drivers","output_summary":"**Critical risk.** Main drivers: 3 prior admissions, insulin increased, 21 medications. Modifiable: medication regimen, discharge support.","output":{"modifiable_drivers":["num_medications","insulin"],"fixed_drivers":["number_inpatient","age_band"]},"citations":[],"tools_used":[{"name":"risk_drivers","args_summary":"top 8","result_summary":"5 increasing, 3 decreasing"}],"mode":"offline","model":null,"started_at":"2026-11-28T10:10:00Z","completed_at":"2026-11-28T10:10:00Z","duration_ms":412,"tokens":null,"error":null}

event: run_completed
data: {"id":88,"status":"completed","steps":[],"result":{"plan_id":3322,"discharge_summary_id":514,"reminder_ids":[772,773],"risk_narrative":"...","plan_summary":"...","intervention_count":6,"medication_review":{"summary":"...","findings":[],"reconciliation_required":true},"followup_schedule":[],"critic":{"verdict":"pass_with_warnings","summary":"...","findings":[],"checks_run":["all_top_drivers_addressed","citations_present","no_dose_instructions"],"revised":false},"citations":[]},"error":null,"usage":{"llm_calls":0,"input_tokens":0,"output_tokens":0}}
```

(The `run_completed` example is abbreviated; the real payload is a complete `AgentRun` including all `AgentRunSummary` fields and every step.)

In offline mode each step is given a small artificial delay (300 to 700 ms) so the live trace is watchable.

---

## 12. Knowledge base (RAG) and care assistant chat

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/kb/documents` | `category?` | `KbDocument[]` |
| GET | `/api/kb/documents/{doc_id}` | | `KbDocumentDetail` |
| GET | `/api/kb/search` | `q` (required), `k?` (default 5, max 20), `category?` | `KbSearchResponse` |
| POST | `/api/chat` | `ChatRequest` | `ChatResponse` |
| GET | `/api/chat/sessions/{session_id}` | | `ChatSession` |
| GET | `/api/chat/suggestions` | `encounter_id?` | `string[]` (starter questions, patient-aware when scoped) |

Chat is retrieval-augmented: the answer cites passages as `[C1]`. With `encounter_id`, the patient context (risk, drivers, diagnoses, medications, plan, tasks) is given to the assistant and `used_patient_context = true`. If no passage clears the retrieval floor and the question is not answerable from the patient context, the assistant says it has no guidance in the knowledge base (`grounded = false`). Omitting `session_id` starts a new session.

```ts
// ---- 12. Knowledge base and chat -------------------------------------------------

export interface KbDocument {
  doc_id: string;
  title: string;
  category: string;
  tags: string[];
  summary: string;
  source: string;
  chunk_count: number;
  word_count: number;
  updated_at: ISODate;
}

export interface KbChunk {
  chunk_id: string;
  section: string;
  text: string;
}

export interface KbDocumentDetail extends KbDocument {
  /** Markdown body. */
  content: string;
  chunks: KbChunk[];
}

export interface KbSearchResult {
  chunk_id: string;
  doc_id: string;
  doc_title: string;
  category: string;
  section: string;
  text: string;
  snippet: string;
  /** Normalised hybrid score 0..1 */
  score: number;
  bm25_score: number;
  tfidf_score: number;
  matched_terms: string[];
}

export interface KbSearchResponse {
  query: string;
  method: string;
  total_chunks: number;
  duration_ms: number;
  results: KbSearchResult[];
}

export interface ChatRequest {
  message: string;
  session_id?: string;
  /** Scope the conversation to one patient. */
  encounter_id?: number;
}

export interface ChatMessage {
  id: number;
  role: 'user' | 'assistant';
  /** Markdown; assistant messages may contain [C#] markers. */
  content: string;
  citations: Citation[];
  /** Null for user messages. */
  mode: LlmMode | null;
  model: string | null;
  grounded: boolean | null;
  created_at: ISODateTime;
}

export interface ChatResponse {
  session_id: string;
  user_message: ChatMessage;
  message: ChatMessage;
  used_patient_context: boolean;
  suggested_questions: string[];
  duration_ms: number;
}

export interface ChatSession {
  id: string;
  encounter_id: number | null;
  title: string;
  created_at: ISODateTime;
  messages: ChatMessage[];
}
```

Example `POST /api/chat`:

```json
{ "message": "What should the 48-hour call cover for this patient?", "encounter_id": 6241 }
```

```json
{
  "session_id": "0b0a6c2e-5a0e-4a59-9a0b-2f6f2d0f7c11",
  "user_message": { "id": 31, "role": "user", "content": "What should the 48-hour call cover for this patient?", "citations": [], "mode": null, "model": null, "grounded": null, "created_at": "2026-11-28T10:20:00Z" },
  "message": {
    "id": 32, "role": "assistant",
    "content": "For Asha Kulkarni (critical risk, heart failure, insulin increased) the call should cover:\n\n1. **Symptoms**: breathlessness, swelling, daily weight [C1]\n2. **Medications**: confirm the new insulin dose is understood and supplies were collected [C2]\n3. **Appointments**: confirm the 7-day visit [C1]",
    "citations": [ { "id": "C1", "doc_id": "follow-up-call-script", "doc_title": "Post-discharge Follow-up Call Script", "section": "Call structure", "chunk_id": "follow-up-call-script#1", "snippet": "Open with identity check, then ask about symptoms since discharge...", "score": 0.88 } ],
    "mode": "offline", "model": null, "grounded": true, "created_at": "2026-11-28T10:20:01Z"
  },
  "used_patient_context": true,
  "suggested_questions": ["Which warning signs should prompt same-day escalation?", "Does this patient meet the home visit criteria?", "What does the protocol say about insulin teach-back?"],
  "duration_ms": 640
}
```

---

## 13. Dashboard analytics

All endpoints accept `department?` (multi). Historical analytics use the `historical` cohort (known outcomes); operational counters use the `active` cohort.

| Method | Path | Query | Response |
|---|---|---|---|
| GET | `/api/dashboard/kpis` | `department?` | `DashboardKpis` |
| GET | `/api/dashboard/readmission-trends` | `months?` (default 12, max 13), `department?` | `ReadmissionTrends` |
| GET | `/api/dashboard/departments` | | `DepartmentSummary[]` |
| GET | `/api/dashboard/risk-distribution` | `cohort?` = `active` (default) \| `historical`, `department?` | `RiskDistribution` |
| GET | `/api/dashboard/top-drivers` | `tier?` (default `high,critical`), `department?`, `limit?` (default 10) | `TopDriver[]` |
| GET | `/api/dashboard/intervention-effectiveness` | `department?` | `InterventionEffectiveness` |
| GET | `/api/dashboard/coordinator-workload` | | `CoordinatorWorkload[]` |

Definitions:

- Readmission rate = `readmitted_30d / discharges` over historical encounters with a known outcome, bucketed by `discharge_date` month (`YYYY-MM`).
- `predicted_rate` = mean model probability of the same encounters (shows calibration over time).
- `delta_vs_prior` on KPIs compares the last 30 days of the historical window with the 30 days before.
- Intervention effectiveness is **observational on synthetic intervention records**; `note` says so and the UI must display it. `estimated_readmissions_avoided` = sum over encounters with completed interventions of `probability * catalog.assumed_rrr` (a modelled estimate, labelled as such).

```ts
// ---- 13. Dashboard ---------------------------------------------------------------

export interface KpiValue {
  value: number;
  /** Change versus the prior period, same unit as value; null if not applicable. */
  delta_vs_prior: number | null;
  /** Which direction is an improvement, for colouring. */
  good_direction: 'up' | 'down' | 'neutral';
}

export interface DashboardKpis {
  /** Historical cohort: observed 30-day readmission rate (0..1). */
  readmission_rate: KpiValue;
  /** Historical cohort: number of discharges with known outcome. */
  historical_discharges: number;
  /** Active cohort. */
  active_patients: number;
  inpatients: number;
  in_followup_window: number;
  high_risk_active: KpiValue;
  critical_active: number;
  /** Mean predicted probability across the active cohort. */
  avg_risk_active: number;
  pending_reviews: KpiValue;
  open_tasks: number;
  overdue_tasks: KpiValue;
  /** completed / (completed + missed), last 30 days; null if no data. */
  followup_completion_rate: number | null;
  /** Share of high and critical active encounters with an active (approved) plan. */
  plan_coverage_high_risk: number;
  /** Sum of probabilities over the active cohort. */
  expected_readmissions_active: number;
  reminders_sent_7d: number;
  agent_runs_total: number;
  as_of: ISODateTime;
}

export interface TrendPoint {
  /** "YYYY-MM" */
  period: string;
  discharges: number;
  readmissions: number;
  /** Observed rate 0..1 */
  rate: number;
  /** Mean predicted probability 0..1 */
  predicted_rate: number;
}

export interface DepartmentTrend {
  department: string;
  points: TrendPoint[];
}

export interface ReadmissionTrends {
  periods: string[];
  overall: TrendPoint[];
  by_department: DepartmentTrend[];
  /** e.g. "Calendar dates are synthetic; outcomes are real dataset labels." */
  note: string;
}

export interface DepartmentSummary {
  department: string;
  beds: number;
  /** Historical cohort */
  discharges: number;
  readmissions: number;
  readmission_rate: number;
  avg_predicted_risk: number;
  avg_length_of_stay: number;
  /** Rate change, last 3 months vs the 3 months before; null if too few data. */
  trend_delta: number | null;
  /** Active cohort */
  active_patients: number;
  high_risk_active: number;
  critical_active: number;
  pending_reviews: number;
  overdue_tasks: number;
}

export interface RiskHistogramBin {
  bin_lower: number;
  bin_upper: number;
  count: number;
  tier: RiskTier;
}

export interface RiskDistribution {
  cohort: Cohort;
  total: number;
  by_tier: { tier: RiskTier; count: number; share_pct: number; avg_probability: number }[];
  histogram: RiskHistogramBin[];
  by_department: { department: string; low: number; moderate: number; high: number; critical: number }[];
  thresholds: TierThresholds;
}

export interface TopDriver {
  feature: string;
  label: string;
  category: DriverCategory;
  modifiable: boolean;
  /** Number of encounters where this feature is among the top 3 risk-increasing drivers. */
  patients: number;
  share_pct: number;
  avg_contribution: number;
}

export interface InterventionEffectRow {
  type: string;
  label: string;
  category: InterventionCategory;
  proposed: number;
  approved: number;
  completed: number;
  cancelled_or_rejected: number;
  /** completed / (approved + in_progress + completed); null if none. */
  completion_rate: number | null;
  /** Share of AI-proposed interventions of this type that clinicians kept at review; null if none reviewed. */
  clinician_acceptance_rate: number | null;
  /** Historical cohort, observational: readmission rate with this intervention completed. */
  readmit_rate_with: number | null;
  /** Historical cohort: rate among high and critical encounters without it. */
  readmit_rate_without: number | null;
  n_with: number;
  n_without: number;
  assumed_rrr: number;
  estimated_readmissions_avoided: number;
}

export interface InterventionEffectiveness {
  rows: InterventionEffectRow[];
  totals: {
    proposed: number;
    approved: number;
    completed: number;
    estimated_readmissions_avoided: number;
  };
  note: string;
}

export interface CoordinatorWorkload {
  coordinator: UserRef;
  assigned_patients: number;
  high_risk_patients: number;
  open_tasks: number;
  overdue_tasks: number;
  due_today: number;
  completed_7d: number;
  /** Sum of est_minutes of open tasks. */
  open_minutes: number;
}
```

Example `ReadmissionTrends` (one period, one department):

```json
{
  "periods": ["2025-11"],
  "overall": [ { "period": "2025-11", "discharges": 498, "readmissions": 55, "rate": 0.1104, "predicted_rate": 0.1121 } ],
  "by_department": [ { "department": "Cardiology", "points": [ { "period": "2025-11", "discharges": 151, "readmissions": 17, "rate": 0.1126, "predicted_rate": 0.1139 } ] } ],
  "note": "Calendar dates are synthetic; outcomes are real dataset labels."
}
```

---

## 14. Bed capacity impact

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/capacity/estimate` | `department?` | `CapacityResult` computed with the default parameters |
| POST | `/api/capacity/simulate` | `CapacityParams` (any subset; omitted = default) | `CapacityResult` |

Model (documented so the frontend can explain it):

```
scope            = active-cohort encounters (optionally one department), treated as a 30-day discharge panel
scale            = horizon_days / 30
baseline         = scale * sum(p_i)                                  expected readmissions with no programme
targeted         = encounters whose effective_tier is in target_tiers
avoided          = scale * coverage * relative_risk_reduction * sum(p_i over targeted)
bed_days_avoided = avoided * avg_readmission_los_days
cost_avoided     = bed_days_avoided * cost_per_bed_day
programme_cost   = scale * coverage * count(targeted) * intervention_cost_per_patient
net_savings      = cost_avoided - programme_cost
roi              = net_savings / programme_cost                      (null when programme_cost is 0)
beds_freed       = bed_days_avoided / horizon_days                   average beds released
```

`current_plans` applies the same arithmetic to what is actually in the system: for each encounter with an active plan, `rrr_i = catalog.combined_rrr(types of approved, in-progress or completed interventions)`. Defaults: `horizon_days = 30`, `coverage = 0.8`, `relative_risk_reduction = 0.20`, `target_tiers = ["high", "critical"]`, `avg_readmission_los_days` = mean length of stay of the historical cohort, `cost_per_bed_day` = `settings.cost_per_bed_day`, `intervention_cost_per_patient = 150`. Every parameter is an assumption and is echoed back in `params` and described in `assumptions`.

```ts
// ---- 14. Capacity ----------------------------------------------------------------

export interface CapacityParams {
  department?: string | null;
  /** 7..365 */
  horizon_days?: number;
  /** Share of targeted patients who receive the programme, 0..1 */
  coverage?: number;
  /** Assumed relative risk reduction for covered patients, 0..0.6 */
  relative_risk_reduction?: number;
  target_tiers?: RiskTier[];
  avg_readmission_los_days?: number;
  cost_per_bed_day?: number;
  intervention_cost_per_patient?: number;
}

export interface CapacityScenario {
  expected_readmissions: number;
  readmissions_avoided: number;
  bed_days_avoided: number;
  beds_freed: number;
  cost_avoided: number;
  programme_cost: number;
  net_savings: number;
  roi: number | null;
}

export interface CapacityDepartmentRow {
  department: string;
  beds: number;
  patients: number;
  targeted_patients: number;
  baseline_readmissions: number;
  readmissions_avoided: number;
  bed_days_avoided: number;
  cost_avoided: number;
  /** Synthetic baseline occupancy 0..1 and the occupancy after releasing beds. */
  baseline_occupancy: number;
  projected_occupancy: number;
}

export interface CapacitySensitivityPoint {
  coverage: number;
  readmissions_avoided: number;
  bed_days_avoided: number;
  net_savings: number;
}

export interface CapacityResult {
  /** Fully resolved parameters (defaults filled in). */
  params: Required<CapacityParams>;
  currency: string;
  patients_in_scope: number;
  targeted_patients: number;
  /** Baseline expected readmissions and bed-days with no programme. */
  baseline_readmissions: number;
  baseline_bed_days: number;
  baseline_cost: number;
  /** The simulated programme. */
  scenario: CapacityScenario;
  /** Same arithmetic using the plans currently approved in the system. */
  current_plans: CapacityScenario & { patients_with_active_plan: number };
  by_department: CapacityDepartmentRow[];
  by_tier: { tier: RiskTier; patients: number; baseline_readmissions: number; readmissions_avoided: number }[];
  /** coverage from 0 to 1 in steps of 0.1 */
  sensitivity: CapacitySensitivityPoint[];
  /** Human-readable list of every assumption used. */
  assumptions: string[];
}
```

Example `POST /api/capacity/simulate`:

```json
{ "horizon_days": 90, "coverage": 0.9, "relative_risk_reduction": 0.25, "target_tiers": ["moderate", "high", "critical"] }
```

---

## 15. Audit log

| Method | Path | Query | Response |
|---|---|---|---|
| GET | `/api/audit` | `encounter_id?`, `patient_id?`, `actor_id?`, `action?` (multi, prefix match allowed with `*`, e.g. `plan.*`), `entity_type?`, `from?`, `to?` (ISO datetimes), `q?`, `page?`, `page_size?` | `Paginated<AuditEntry>` newest first |
| GET | `/api/audit/actions` | | `string[]` (distinct actions, for the filter) |

```ts
// ---- 15. Audit -------------------------------------------------------------------

export interface AuditEntry {
  id: number;
  at: ISODateTime;
  actor_id: number | null;
  actor_name: string;
  /** UserRole or "system" */
  actor_role: string;
  action: string;
  entity_type: string;
  entity_id: number | null;
  encounter_id: number | null;
  patient_id: number | null;
  patient_name: string | null;
  summary: string;
  details: Record<string, unknown> | null;
}
```

```json
{
  "id": 9912, "at": "2026-11-28T10:02:00Z", "actor_id": 1, "actor_name": "Dr. Meera Iyer", "actor_role": "clinician",
  "action": "plan.reviewed", "entity_type": "plan", "entity_id": 3310, "encounter_id": 6241, "patient_id": 6204, "patient_name": "Asha Kulkarni",
  "summary": "Plan v1 modified: 1 intervention removed, 1 added; 5 follow-up tasks created",
  "details": { "decision": "modify", "before": { "status": "pending_review" }, "after": { "status": "modified" }, "notes": "Daughter stays with her for two weeks: replace home visit with a call series." }
}
```

---

## 16. Endpoint index

```
GET    /api/health
GET    /api/system/status
GET    /api/system/reference
GET    /api/users
GET    /api/users/me

GET    /api/patients
POST   /api/patients
GET    /api/patients/upload/template
POST   /api/patients/upload
GET    /api/patients/{patient_id}
GET    /api/encounters/{encounter_id}
PATCH  /api/encounters/{encounter_id}
POST   /api/encounters/{encounter_id}/rescore
POST   /api/encounters/{encounter_id}/discharge
POST   /api/encounters/{encounter_id}/outcome
GET    /api/encounters/{encounter_id}/timeline

GET    /api/encounters/{encounter_id}/risk
GET    /api/encounters/{encounter_id}/risk/history
POST   /api/risk/what-if
POST   /api/risk/score
GET    /api/model/card

GET    /api/worklist
POST   /api/worklist/assign
GET    /api/worklist/export

GET    /api/interventions/catalog
GET    /api/interventions
PATCH  /api/interventions/{intervention_id}
DELETE /api/interventions/{intervention_id}
GET    /api/encounters/{encounter_id}/plans
POST   /api/encounters/{encounter_id}/plans/regenerate
GET    /api/plans/{plan_id}
POST   /api/plans/{plan_id}/interventions

GET    /api/reviews/queue
GET    /api/reviews/stats
GET    /api/reviews
POST   /api/reviews

GET    /api/followups
GET    /api/followups/summary
POST   /api/followups
GET    /api/followups/{task_id}
PATCH  /api/followups/{task_id}

GET    /api/reminders
GET    /api/reminders/stats
POST   /api/reminders/generate
POST   /api/reminders/run-due
GET    /api/reminders/{reminder_id}
PATCH  /api/reminders/{reminder_id}
POST   /api/reminders/{reminder_id}/send

GET    /api/encounters/{encounter_id}/discharge-summary
POST   /api/encounters/{encounter_id}/discharge-summary
GET    /api/discharge-summaries/{summary_id}
PATCH  /api/discharge-summaries/{summary_id}
GET    /api/discharge-summaries/{summary_id}/text

GET    /api/agents
GET    /api/agents/runs
POST   /api/agents/runs
GET    /api/agents/runs/{run_id}
GET    /api/agents/runs/{run_id}/stream        (SSE)

GET    /api/kb/documents
GET    /api/kb/documents/{doc_id}
GET    /api/kb/search
POST   /api/chat
GET    /api/chat/suggestions
GET    /api/chat/sessions/{session_id}

GET    /api/dashboard/kpis
GET    /api/dashboard/readmission-trends
GET    /api/dashboard/departments
GET    /api/dashboard/risk-distribution
GET    /api/dashboard/top-drivers
GET    /api/dashboard/intervention-effectiveness
GET    /api/dashboard/coordinator-workload

GET    /api/capacity/estimate
POST   /api/capacity/simulate

GET    /api/audit
GET    /api/audit/actions
```

Route-ordering note for the backend: register fixed paths before parameterised ones (`/patients/upload/template` before `/patients/{patient_id}`, `/reviews/queue` and `/reviews/stats` before any `/reviews/{id}`, `/followups/summary` before `/followups/{task_id}`, `/reminders/stats`, `/reminders/generate`, `/reminders/run-due` before `/reminders/{reminder_id}`, `/interventions/catalog` before `/interventions/{intervention_id}`).
