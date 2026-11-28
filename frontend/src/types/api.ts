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
