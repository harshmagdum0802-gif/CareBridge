/* Typed client for the CareBridge REST API (docs/API_CONTRACT.md). Every screen goes through here. */
import type * as T from '../types/api';

const BASE = '/api';
const USER_KEY = 'cb.userId';

let currentUserId: number = (() => {
  try {
    const v = Number(localStorage.getItem(USER_KEY));
    return Number.isFinite(v) && v > 0 ? v : 1;
  } catch {
    return 1;
  }
})();

export function getUserId(): number {
  return currentUserId;
}
export function setUserId(id: number): void {
  currentUserId = id;
  try {
    localStorage.setItem(USER_KEY, String(id));
  } catch {
    /* storage unavailable: keep in memory */
  }
}

const AUTH_KEY = 'cb.signedIn';
let signedIn: boolean = (() => {
  try {
    return localStorage.getItem(AUTH_KEY) === '1';
  } catch {
    return false;
  }
})();

export function isSignedIn(): boolean {
  return signedIn;
}
export function setSignedIn(on: boolean): void {
  signedIn = on;
  try {
    if (on) localStorage.setItem(AUTH_KEY, '1');
    else localStorage.removeItem(AUTH_KEY);
  } catch {
    /* storage unavailable: keep in memory */
  }
}

export class ApiRequestError extends Error {
  status: number;
  code: T.ErrorCode | 'network_error';
  details: Record<string, unknown> | null;
  constructor(status: number, code: T.ErrorCode | 'network_error', message: string, details: Record<string, unknown> | null = null) {
    super(message);
    this.name = 'ApiRequestError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
  /** Field path -> message, for 422 validation errors. */
  get fields(): Record<string, string> {
    const f = this.details?.['fields'];
    return f && typeof f === 'object' ? (f as Record<string, string>) : {};
  }
}

export type QueryValue = string | number | boolean | null | undefined | readonly (string | number)[];
export type Query = Record<string, QueryValue>;

export function qs(params?: Query): string {
  if (!params) return '';
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '') continue;
    if (Array.isArray(v)) {
      if (v.length) sp.set(k, v.join(','));
    } else {
      sp.set(k, String(v));
    }
  }
  const s = sp.toString();
  return s ? `?${s}` : '';
}

async function parseError(res: Response): Promise<ApiRequestError> {
  try {
    const body = (await res.json()) as Partial<T.ApiError> & { detail?: unknown };
    if (body.error) return new ApiRequestError(res.status, body.error.code, body.error.message, body.error.details);
    if (body.detail) return new ApiRequestError(res.status, 'internal_error', typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail));
  } catch {
    /* not JSON */
  }
  const hint = res.status === 502 || res.status === 504 || res.status === 500 ? 'The API is not reachable. Is the backend running on port 8000?' : res.statusText;
  return new ApiRequestError(res.status, 'internal_error', hint || `Request failed (${res.status})`);
}

async function raw(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set('X-User-Id', String(currentUserId));
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  let res: Response;
  try {
    res = await fetch(BASE + path, { ...init, headers });
  } catch {
    throw new ApiRequestError(0, 'network_error', 'Cannot reach the CareBridge API. Check that the backend is running.');
  }
  if (!res.ok) throw await parseError(res);
  return res;
}

async function request<R>(path: string, init: RequestInit = {}): Promise<R> {
  const res = await raw(path, init);
  if (res.status === 204) return undefined as R;
  return (await res.json()) as R;
}

const get = <R>(path: string, params?: Query) => request<R>(path + qs(params));
const send = <R>(method: 'POST' | 'PATCH' | 'DELETE', path: string, body?: unknown) =>
  request<R>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });

/** Download a text attachment through fetch (so the X-User-Id header is sent) and save it. */
async function download(path: string, filename: string): Promise<void> {
  const res = await raw(path);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const api = {
  // 2. system
  health: () => get<T.Health>('/health'),
  systemStatus: () => get<T.SystemStatus>('/system/status'),
  reference: () => get<T.ReferenceData>('/system/reference'),
  users: (role?: T.UserRole) => get<T.User[]>('/users', { role }),
  me: () => get<T.User>('/users/me'),

  // 3. patients and encounters
  patients: (q: Query) => get<T.Paginated<T.PatientListItem>>('/patients', q),
  patient: (id: number) => get<T.PatientDetail>(`/patients/${id}`),
  createPatient: (body: T.PatientCreate) => send<T.EncounterDetail>('POST', '/patients', body),
  downloadTemplate: () => download('/patients/upload/template', 'patient_upload_template.csv'),
  uploadPatients: (file: File, status: T.EncounterStatus) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('status', status);
    return request<T.CsvUploadResult>('/patients/upload', { method: 'POST', body: fd });
  },
  encounter: (id: number) => get<T.EncounterDetail>(`/encounters/${id}`),
  updateEncounter: (id: number, body: T.EncounterUpdate) => send<T.EncounterDetail>('PATCH', `/encounters/${id}`, body),
  rescore: (id: number) => send<T.RiskAssessment>('POST', `/encounters/${id}/rescore`),
  discharge: (id: number, body: T.DischargeRequest = {}) => send<T.EncounterDetail>('POST', `/encounters/${id}/discharge`, body),
  recordOutcome: (id: number, body: T.OutcomeRequest) => send<T.EncounterDetail>('POST', `/encounters/${id}/outcome`, body),
  timeline: (id: number) => get<T.TimelineEvent[]>(`/encounters/${id}/timeline`),

  // 4. risk
  riskHistory: (id: number) => get<T.RiskAssessment[]>(`/encounters/${id}/risk/history`),
  whatIf: (body: T.WhatIfRequest) => send<T.WhatIfResponse>('POST', '/risk/what-if', body),
  score: (features: Partial<T.PatientFeatures>) => send<T.RiskPrediction>('POST', '/risk/score', { features }),
  modelCard: () => get<T.ModelCard>('/model/card'),

  // 5. worklist
  worklist: (q: Query) => get<T.WorklistResponse>('/worklist', q),
  assign: (body: T.AssignRequest) => send<T.AssignResponse>('POST', '/worklist/assign', body),
  exportWorklist: (q: Query) => download('/worklist/export' + qs(q), 'worklist.csv'),

  // 6. plans and interventions
  catalog: () => get<T.InterventionCatalogItem[]>('/interventions/catalog'),
  plans: (encounterId: number) => get<T.InterventionPlan[]>(`/encounters/${encounterId}/plans`),
  regeneratePlan: (encounterId: number) => send<T.InterventionPlan>('POST', `/encounters/${encounterId}/plans/regenerate`),
  addIntervention: (planId: number, body: T.InterventionCreate) => send<T.Intervention>('POST', `/plans/${planId}/interventions`, body),
  updateIntervention: (id: number, body: T.InterventionUpdate) => send<T.Intervention>('PATCH', `/interventions/${id}`, body),
  deleteIntervention: (id: number) => send<void>('DELETE', `/interventions/${id}`),

  // 7. reviews
  reviewQueue: (q: Query) => get<T.Paginated<T.ReviewQueueItem>>('/reviews/queue', q),
  reviewStats: () => get<T.ReviewStats>('/reviews/stats'),
  reviews: (q: Query) => get<T.Paginated<T.Review>>('/reviews', q),
  submitReview: (body: T.ReviewDecisionRequest) => send<T.ReviewDecisionResponse>('POST', '/reviews', body),

  // 8. follow-ups
  followups: (q: Query) => get<T.FollowupListResponse>('/followups', q),
  followupSummary: (assigned_to?: number | string) => get<T.FollowupSummary>('/followups/summary', { assigned_to }),
  createFollowup: (body: T.FollowupCreate) => send<T.FollowupTask>('POST', '/followups', body),
  updateFollowup: (id: number, body: T.FollowupUpdate) => send<T.FollowupTask>('PATCH', `/followups/${id}`, body),

  // 9. reminders
  reminders: (q: Query) => get<T.Paginated<T.Reminder>>('/reminders', q),
  reminderStats: () => get<T.ReminderStats>('/reminders/stats'),
  generateReminder: (body: T.ReminderGenerateRequest) => send<T.Reminder>('POST', '/reminders/generate', body),
  updateReminder: (id: number, body: T.ReminderUpdate) => send<T.Reminder>('PATCH', `/reminders/${id}`, body),
  sendReminder: (id: number) => send<T.Reminder>('POST', `/reminders/${id}/send`),
  runDueReminders: (within_hours = 48) => send<T.RunDueResponse>('POST', '/reminders/run-due', { within_hours }),

  // 10. discharge summaries
  summaries: (encounterId: number, q?: Query) => get<T.DischargeSummary[]>(`/encounters/${encounterId}/discharge-summary`, q),
  generateSummary: (encounterId: number, body: T.DischargeSummaryGenerateRequest) =>
    send<T.DischargeSummary>('POST', `/encounters/${encounterId}/discharge-summary`, body),
  updateSummary: (id: number, body: T.DischargeSummaryUpdate) => send<T.DischargeSummary>('PATCH', `/discharge-summaries/${id}`, body),
  downloadSummaryText: (id: number) => download(`/discharge-summaries/${id}/text`, `discharge-summary-${id}.txt`),

  // 11. agents
  agents: () => get<T.AgentInfo[]>('/agents'),
  startAgentRun: (body: T.AgentRunRequest) => send<T.AgentRun>('POST', '/agents/runs', body),
  agentRuns: (q: Query) => get<T.Paginated<T.AgentRunSummary>>('/agents/runs', q),
  agentRun: (id: number) => get<T.AgentRun>(`/agents/runs/${id}`),
  agentStreamUrl: (id: number) => `${BASE}/agents/runs/${id}/stream`,

  // 12. knowledge base and chat
  kbDocuments: (category?: string) => get<T.KbDocument[]>('/kb/documents', { category }),
  kbDocument: (docId: string) => get<T.KbDocumentDetail>(`/kb/documents/${encodeURIComponent(docId)}`),
  kbSearch: (q: string, k = 8, category?: string) => get<T.KbSearchResponse>('/kb/search', { q, k, category }),
  chat: (body: T.ChatRequest) => send<T.ChatResponse>('POST', '/chat', body),
  chatSuggestions: (encounter_id?: number) => get<string[]>('/chat/suggestions', { encounter_id }),

  // 13. dashboard
  kpis: (department?: string) => get<T.DashboardKpis>('/dashboard/kpis', { department }),
  trends: (months = 12, department?: string) => get<T.ReadmissionTrends>('/dashboard/readmission-trends', { months, department }),
  departments: () => get<T.DepartmentSummary[]>('/dashboard/departments'),
  riskDistribution: (cohort: T.Cohort = 'active', department?: string) => get<T.RiskDistribution>('/dashboard/risk-distribution', { cohort, department }),
  topDrivers: (department?: string, limit = 8) => get<T.TopDriver[]>('/dashboard/top-drivers', { department, limit }),
  interventionEffectiveness: (department?: string) => get<T.InterventionEffectiveness>('/dashboard/intervention-effectiveness', { department }),
  coordinatorWorkload: () => get<T.CoordinatorWorkload[]>('/dashboard/coordinator-workload'),

  // 14. capacity
  capacityEstimate: (department?: string) => get<T.CapacityResult>('/capacity/estimate', { department }),
  capacitySimulate: (body: T.CapacityParams) => send<T.CapacityResult>('POST', '/capacity/simulate', body),

  // 15. audit
  audit: (q: Query) => get<T.Paginated<T.AuditEntry>>('/audit', q),
  auditActions: () => get<string[]>('/audit/actions'),
};

export function errorMessage(e: unknown): string {
  if (e instanceof ApiRequestError) {
    const fields = Object.entries(e.fields);
    if (fields.length) return `${e.message}: ${fields.map(([k, v]) => `${k} ${v}`).join('; ')}`;
    return e.message;
  }
  return e instanceof Error ? e.message : 'Something went wrong';
}
