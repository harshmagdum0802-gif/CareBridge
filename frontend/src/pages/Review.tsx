import { useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query';
import { Check, ClipboardCheck, Clock, ExternalLink, Lock, Pencil, Plus, Search, ShieldCheck, Trash2, Undo2, X } from 'lucide-react';
import type { InterventionPriority, OwnerRole, PlanInterventionEdit, ReviewDecision, ReviewDecisionRequest, ReviewModifications, ReviewQueueItem, RiskTier } from '../types/api';
import { api } from '../lib/api';
import { TIERS, TIER_LABEL, fmtDateTime, hours, humanize, relTime } from '../lib/format';
import { ROLE_LABEL, useSession } from '../lib/session';
import { Badge, Button, Callout, Card, EmptyState, ErrorState, Field, PageHeader, Segmented, Select, SkeletonRows, cx, useDebounced, useToast } from '../components/ui';
import { DriverWaterfall, PlanStatusBadge, RiskReviewBadge, SummaryStatusBadge, TierBadge } from '../components/risk';
import { PlanView, SummaryDocument, dueText } from '../components/PlanView';
import { useRefresh } from '../components/followup';
import { SummaryEditor } from './encounter/SummaryTab';

const OWNER_ROLES: OwnerRole[] = ['coordinator', 'clinician', 'pharmacist', 'nurse', 'social_worker'];
const PRIORITIES: InterventionPriority[] = ['urgent', 'high', 'routine'];

/** Approve / modify / reject with notes. `modify` content is supplied by the caller. */
function DecisionPanel({ allowed, lockedReason, labels, onSubmit, pending, modifyContent, modifyValid = true, notesRequiredFor = ['reject'], onModeChange }: {
  allowed: boolean; lockedReason: string; labels: Record<ReviewDecision, string>; onSubmit: (decision: ReviewDecision, notes: string) => void; pending: boolean;
  modifyContent?: ReactNode; modifyValid?: boolean; notesRequiredFor?: ReviewDecision[]; onModeChange?: (m: ReviewDecision | null) => void;
}) {
  const [mode, setModeRaw] = useState<ReviewDecision | null>(null);
  const [notes, setNotes] = useState('');
  const setMode = (m: ReviewDecision | null) => { setModeRaw(m); onModeChange?.(m); };
  if (!allowed) return <Callout title={<span className="inline-flex items-center gap-1.5"><Lock size={12} aria-hidden /> Sign-off not available</span>}>{lockedReason}</Callout>;
  const needNotes = mode !== null && notesRequiredFor.includes(mode);
  const valid = mode !== null && (!needNotes || notes.trim().length >= 3) && (mode !== 'modify' || modifyValid);
  return (
    <div className="rounded-xl border border-line-strong bg-surface-2 p-3">
      {mode === null ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="eyebrow mr-1">Your decision</span>
          <Button variant="primary" size="sm" icon={<Check size={13} aria-hidden />} onClick={() => setMode('approve')}>{labels.approve}</Button>
          <Button size="sm" icon={<Pencil size={13} aria-hidden />} onClick={() => setMode('modify')}>{labels.modify}</Button>
          <Button variant="danger" size="sm" icon={<X size={13} aria-hidden />} onClick={() => setMode('reject')}>{labels.reject}</Button>
        </div>
      ) : (
        <div className="space-y-3 anim-fade">
          <div className="flex items-center justify-between gap-2"><span className="text-[13.5px] font-semibold">{labels[mode]}</span>
            <Button size="sm" variant="ghost" icon={<Undo2 size={12} aria-hidden />} onClick={() => setMode(null)}>Back</Button></div>
          {mode === 'modify' && modifyContent}
          <Field label={needNotes ? 'Notes (required)' : 'Notes (optional)'} hint="Recorded with your name in the audit trail." error={needNotes && notes.length > 0 && notes.trim().length < 3 ? 'Please give a short reason.' : undefined}>
            <textarea className="input" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder={mode === 'reject' ? 'Why is this not appropriate for the patient?' : 'Clinical reasoning, context the model could not see...'} data-autofocus />
          </Field>
          <div className="flex justify-end"><Button variant={mode === 'reject' ? 'danger' : 'primary'} disabled={!valid} loading={pending} onClick={() => onSubmit(mode, notes.trim())}>Sign and record: {labels[mode].toLowerCase()}</Button></div>
        </div>
      )}
    </div>
  );
}

interface EditRow extends PlanInterventionEdit { key: string; keep: boolean; isNew: boolean; label: string }

function PlanEditor({ item, rows, setRows, summary, setSummary }: { item: ReviewQueueItem; rows: EditRow[]; setRows: (fn: (r: EditRow[]) => EditRow[]) => void; summary: string; setSummary: (s: string) => void }) {
  const { reference } = useSession();
  const catalog = reference?.intervention_catalog ?? [];
  const used = new Set(rows.filter((r) => r.keep).map((r) => r.type));
  const patch = (key: string, p: Partial<EditRow>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...p } : r)));
  return (
    <div className="space-y-2">
      <Field label="Plan summary"><textarea className="input" rows={2} value={summary} onChange={(e) => setSummary(e.target.value)} /></Field>
      <div className="label !mb-0">Final intervention list ({rows.filter((r) => r.keep).length} kept)</div>
      <ul className="m-0 list-none space-y-2 p-0">
        {rows.map((r) => (
          <li key={r.key} className={cx('rounded-xl border bg-surface p-2.5', r.keep ? 'border-line' : 'border-dashed border-line opacity-60')}>
            <div className="flex flex-wrap items-center gap-2">
              <label className="flex min-w-0 flex-1 items-center gap-2 text-[13px] font-semibold"><input type="checkbox" checked={r.keep} onChange={(e) => patch(r.key, { keep: e.target.checked })} aria-label={`Keep ${r.label}`} />
                <span className={cx('truncate', !r.keep && 'line-through')}>{r.title || r.label}</span>{r.isNew && <Badge tone="info">Added by you</Badge>}</label>
              {r.isNew && <button type="button" className="btn btn-ghost btn-sm" aria-label={`Remove ${r.label}`} onClick={() => setRows((rs) => rs.filter((x) => x.key !== r.key))}><Trash2 size={13} aria-hidden /></button>}
            </div>
            {r.keep && (
              <div className="mt-2 grid gap-2 sm:grid-cols-[1fr_120px_150px_110px]">
                <input className="input" aria-label="Title" value={r.title ?? ''} onChange={(e) => patch(r.key, { title: e.target.value })} />
                <select className="input" aria-label="Priority" value={r.priority} onChange={(e) => patch(r.key, { priority: e.target.value as InterventionPriority })}>{PRIORITIES.map((p) => <option key={p} value={p}>{humanize(p)}</option>)}</select>
                <select className="input" aria-label="Owner role" value={r.owner_role} onChange={(e) => patch(r.key, { owner_role: e.target.value as OwnerRole })}>{OWNER_ROLES.map((o) => <option key={o} value={o}>{ROLE_LABEL[o]}</option>)}</select>
                <label className="flex items-center gap-1.5 text-[12px] text-ink-3">Day<input type="number" min={0} max={60} className="input num" aria-label="Due day after discharge" value={r.due_in_days ?? 0} onChange={(e) => patch(r.key, { due_in_days: Math.max(0, Number(e.target.value) || 0) })} /></label>
              </div>
            )}
          </li>
        ))}
      </ul>
      <div className="flex items-center gap-2"><Plus size={14} className="text-ink-3" aria-hidden />
        <select className="input" aria-label="Add an intervention from the catalog" value="" onChange={(e) => {
          const c = catalog.find((x) => x.type === e.target.value);
          if (c) setRows((rs) => [...rs, { key: `new-${c.type}-${rs.length}`, keep: true, isNew: true, label: c.label, type: c.type, title: c.label, priority: 'high', owner_role: c.owner_role, due_in_days: c.schedule_offsets_days[0] ?? 0 }]);
        }}>
          <option value="">Add an intervention from the catalog...</option>
          {catalog.filter((c) => !used.has(c.type)).map((c) => <option key={c.type} value={c.type}>{c.label} ({ROLE_LABEL[c.owner_role]})</option>)}
        </select></div>
      <p className="m-0 text-[11.5px] text-ink-3">Unticked items are recorded as rejected for {item.patient.name}. Follow-up tasks are created for every item you keep.</p>
    </div>
  );
}

function ReviewDetail({ item }: { item: ReviewQueueItem }) {
  const { canReview, user } = useSession();
  const toast = useToast();
  const refresh = useRefresh();
  const tier = item.risk.effective_tier;
  const [overrideTier, setOverrideTier] = useState<RiskTier | ''>('');
  const [planEditing, setPlanEditing] = useState(false);
  const [rows, setRows] = useState<EditRow[]>([]);
  const [planSummary, setPlanSummary] = useState('');
  const [summaryEdits, setSummaryEdits] = useState<Record<number, ReviewModifications>>({});
  const [summaryEditing, setSummaryEditing] = useState<number | null>(null);

  useEffect(() => {
    setOverrideTier('');
    setPlanEditing(false);
    setSummaryEditing(null);
    setPlanSummary(item.plan?.summary ?? '');
    setRows((item.plan?.interventions ?? []).filter((iv) => iv.status !== 'rejected').map((iv) => ({ key: `iv-${iv.id}`, keep: true, isNew: false, label: iv.title, id: iv.id, type: iv.type, title: iv.title, priority: iv.priority, owner_role: iv.owner_role, due_in_days: iv.due_in_days })));
  }, [item.encounter_id, item.plan?.id, item.plan?.status]);

  const decide = useMutation({
    mutationFn: (body: ReviewDecisionRequest) => api.submitReview(body),
    onSuccess: (r) => {
      const what = r.review.target_type === 'risk_flag' ? 'Risk flag' : r.review.target_type === 'plan' ? 'Care plan' : 'Discharge summary';
      toast.success(`${what}: ${humanize(r.new_status)}`, [r.created_task_ids.length ? `${r.created_task_ids.length} follow-up tasks created.` : '', r.remaining_pending.length ? `${r.remaining_pending.length} item(s) still pending for this patient.` : 'Nothing else is pending for this patient.'].filter(Boolean).join(' '));
      refresh();
    },
    onError: (e) => toast.error('The decision was not recorded', e),
  });
  const pendingTypes = new Set(item.pending.map((p) => `${p.target_type}:${p.target_id}`));
  const roleReason = !item.can_review || !user ? `Your role (${user ? ROLE_LABEL[user.role] : 'unknown'}) may not sign off items for a ${TIER_LABEL[tier].toLowerCase()}-risk patient. Switch to a clinician in the top bar.` : '';
  const plan = item.plan;
  const planOpen = plan !== null && (plan.status === 'draft' || plan.status === 'pending_review');
  const kept = rows.filter((r) => r.keep);

  return (
    <div className="space-y-4">
      <section className="card px-5 py-4">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-[24px] font-semibold leading-tight">{item.patient.name}</h2>
          <TierBadge tier={tier} score={item.risk.risk_score} size="lg" overridden={tier !== item.risk.tier} />
          {item.waiting_hours !== null && <Badge tone="warn" icon={<Clock size={10} aria-hidden />}>Waiting {hours(item.waiting_hours)}</Badge>}
          <Link to={`/encounters/${item.encounter_id}`} className="btn btn-ghost btn-sm ml-auto">Open patient 360 <ExternalLink size={12} aria-hidden /></Link>
        </div>
        <div className="mt-1 text-[13px] text-ink-2">{item.patient.age} years, {item.patient.gender} · {item.patient.mrn} · {item.encounter.department} · {item.encounter.status === 'inpatient' ? `inpatient, expected discharge ${item.encounter.expected_discharge_date ?? 'not set'}` : `discharged ${item.encounter.discharge_date}`}</div>
        <div className="mt-2 flex flex-wrap gap-1.5">
          {item.diagnoses.map((dx) => <span key={dx.position} className="chip">{dx.position === 1 ? 'Primary: ' : ''}{dx.description}</span>)}
          {item.medications.map((m) => <span key={m.name} className="chip">{m.name}{m.status !== 'Steady' ? ` (${m.change_text})` : ''}</span>)}
          {Object.entries(item.flags).filter(([, v]) => v).map(([k]) => <span key={k} className="chip" style={{ background: 'var(--surface)' }}>{humanize(k)}</span>)}
        </div>
      </section>

      <div className="grid items-start gap-4 2xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <Card title="1. Risk flag" subtitle={`Model ${item.risk.model_version} · ${item.risk.percentile.toFixed(0)}th percentile · scored ${relTime(item.risk.created_at)}`} actions={<RiskReviewBadge status={item.risk.review_status} />}>
          <DriverWaterfall drivers={item.risk.drivers} />
          {item.risk.reviewed_by && <Callout className="mt-3" tone="good" title={`${humanize(item.risk.review_status)} by ${item.risk.reviewed_by.name}, ${fmtDateTime(item.risk.reviewed_at)}`}>{item.risk.review_notes || 'No notes recorded.'}</Callout>}
          <div className="mt-3">
            <DecisionPanel key={`risk-${item.risk.id}-${item.risk.review_status}`} allowed={item.can_review && canReview(tier, 'risk_flag')} lockedReason={roleReason || 'Only a clinician can confirm, override or dismiss a risk flag.'} pending={decide.isPending}
              labels={{ approve: 'Confirm flag', modify: 'Override tier', reject: 'Dismiss flag' }} notesRequiredFor={['reject', 'modify']} modifyValid={overrideTier !== '' && overrideTier !== item.risk.tier}
              modifyContent={<Field label="Clinician-assigned tier" hint="Worklist, review rules and analytics will use your tier instead of the model's.">
                <Select label="Override tier" value={overrideTier} onChange={setOverrideTier} placeholder="Choose a tier" options={TIERS.filter((t) => t !== item.risk.tier).map((t) => ({ value: t, label: TIER_LABEL[t] }))} /></Field>}
              onSubmit={(decision, notes) => decide.mutate({ target_type: 'risk_flag', target_id: item.risk.id, decision, notes: notes || undefined, modifications: decision === 'modify' && overrideTier ? { override_tier: overrideTier } : undefined })} />
          </div>
        </Card>

        <Card title="2. Drafted care plan and evidence" subtitle={plan ? `Version ${plan.version} from the ${plan.source === 'agents' ? 'AI care team' : plan.source === 'rules' ? 'rules engine' : 'care team'}` : undefined} actions={plan ? <PlanStatusBadge status={plan.status} /> : undefined}>
          {!plan ? <EmptyState icon={<ClipboardCheck size={22} aria-hidden />} title="No plan drafted" body="Open the patient to draft one with the rules engine or the AI care team." /> : (
            <>
              <PlanView plan={plan} hideInterventions={planEditing} />
              {planOpen ? (
                <div className="mt-4">
                  <DecisionPanel key={`plan-${plan.id}-${plan.status}`} allowed={item.can_review && canReview(tier, 'plan')} lockedReason={roleReason || 'High and critical plans need a clinician.'} pending={decide.isPending}
                    labels={{ approve: 'Approve plan', modify: 'Edit and approve', reject: 'Reject plan' }} onModeChange={(m) => setPlanEditing(m === 'modify')} modifyValid={kept.length > 0}
                    modifyContent={<PlanEditor item={item} rows={rows} setRows={setRows} summary={planSummary} setSummary={setPlanSummary} />}
                    onSubmit={(decision, notes) => decide.mutate({ target_type: 'plan', target_id: plan.id, decision, notes: notes || undefined,
                      modifications: decision === 'modify' ? { summary: planSummary !== plan.summary ? planSummary : undefined,
                        interventions: kept.map(({ id, type, title, priority, owner_role, due_in_days }) => ({ id, type, title, priority, owner_role, due_in_days })) } : undefined })} />
                  {!planEditing && plan.interventions.length > 0 && <p className="mt-2 text-[12px] text-ink-3">Approving creates follow-up tasks: {plan.interventions.filter((i) => i.status === 'proposed').map((i) => `${i.title} (${dueText(i)})`).slice(0, 3).join('; ')}{plan.interventions.length > 3 ? '...' : ''}</p>}
                </div>
              ) : !pendingTypes.has(`plan:${plan.id}`) && <p className="mt-3 text-[12.5px] text-ink-3">This plan version is not awaiting a decision.</p>}
            </>
          )}
        </Card>
      </div>

      {item.discharge_summaries.map((s, idx) => (
        <Card key={s.id} title={`${3 + idx}. Discharge summary (${s.content.language_name})`} subtitle="Patient-facing instructions. Only an approved summary can be printed or sent." actions={<SummaryStatusBadge status={s.status} />}>
          <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]">
            {summaryEditing === s.id ? <SummaryEditor summary={s} onChange={(v) => setSummaryEdits((m) => ({ ...m, [s.id]: v }))} /> : <SummaryDocument summary={s} />}
            <div className="space-y-3">
              <div><div className="eyebrow mb-1">Clinician summary (English)</div><p className="m-0 text-[13px] text-ink-2">{s.content.clinician_summary}</p></div>
              <DecisionPanel key={`sum-${s.id}-${s.status}`} allowed={item.can_review && canReview(tier, 'discharge_summary')} lockedReason={roleReason || 'Every discharge summary needs a clinician.'} pending={decide.isPending}
                labels={{ approve: 'Approve for patient', modify: 'Edit and approve', reject: 'Reject summary' }} onModeChange={(m) => setSummaryEditing(m === 'modify' ? s.id : null)}
                modifyContent={<Callout>Edit the document on the left, then sign. Your edited text becomes the approved version.</Callout>}
                onSubmit={(decision, notes) => decide.mutate({ target_type: 'discharge_summary', target_id: s.id, decision, notes: notes || undefined, modifications: decision === 'modify' ? summaryEdits[s.id] : undefined })} />
            </div>
          </div>
        </Card>
      ))}

      {item.recent_reviews.length > 0 && (
        <Card title="Decision history" subtitle="Most recent decisions for this encounter">
          <ul className="m-0 list-none space-y-2 p-0">
            {item.recent_reviews.map((r) => (
              <li key={r.id} className="flex flex-wrap items-start gap-2 border-b border-line pb-2 text-[13px] last:border-0 last:pb-0">
                <Badge tone={r.decision === 'approve' ? 'good' : r.decision === 'reject' ? 'critical' : 'info'}>{humanize(r.decision)}</Badge>
                <span className="font-semibold">{humanize(r.target_type)}</span><span className="text-ink-2">by {r.reviewer.name}</span><span className="ml-auto text-[12px] text-ink-3 num">{fmtDateTime(r.created_at)}</span>
                {r.notes && <p className="m-0 w-full text-[12.5px] text-ink-2">"{r.notes}"</p>}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

export default function Review() {
  const [sp, setSp] = useSearchParams();
  const wanted = sp.get('encounter') ? Number(sp.get('encounter')) : null;
  const { reference, persona } = useSession();
  const [status, setStatus] = useState<'pending' | 'all'>('pending');
  const [tier, setTier] = useState<RiskTier | ''>('');
  const [department, setDepartment] = useState('');
  const [search, setSearch] = useState('');
  const q = useDebounced(search.trim());
  const params = { status, tier, department, q, sort: 'priority', page_size: 100 };
  const queue = useQuery({ queryKey: ['review-queue', params], queryFn: () => api.reviewQueue(params), placeholderData: keepPreviousData });
  const stats = useQuery({ queryKey: ['review-stats'], queryFn: api.reviewStats });
  const items = useMemo(() => queue.data?.items ?? [], [queue.data]);
  const [selectedId, setSelectedId] = useState<number | null>(wanted);
  useEffect(() => { if (wanted !== null) setSelectedId(wanted); }, [wanted]);
  const selected = items.find((i) => i.encounter_id === selectedId) ?? items[0] ?? null;
  const pick = (id: number) => { setSelectedId(id); if (wanted !== null) setSp({}, { replace: true }); };
  const s = stats.data;

  return (
    <div>
      <PageHeader eyebrow="Human in the loop" title="Clinician review"
        description="Every AI output is a draft. Confirm or override the risk flag, sign off or edit the plan, and approve what the patient will read."
        actions={<Segmented label="Queue scope" value={status} onChange={setStatus} options={[{ value: 'pending', label: `Pending${s ? ` (${s.pending_total})` : ''}` }, { value: 'all', label: 'All reviewed' }]} />} />
      <Callout className="mb-4" tone={persona === 'clinician' ? 'info' : 'warn'} title={<span className="inline-flex items-center gap-1.5"><ShieldCheck size={13} aria-hidden /> Sign-off rule</span>}>
        High and critical risk flags, their care plans and every discharge summary require a clinician. Plans for low and moderate risk may also be approved by a care coordinator. Nothing creates follow-up tasks or reaches a patient before sign-off, and each decision is written to the audit log.
        {persona !== 'clinician' && ' You are not signed in as a clinician, so most decisions here are read-only for you.'}
      </Callout>

      <div className="grid items-start gap-4 lg:grid-cols-[300px_minmax(0,1fr)]">
        <Card flush className="lg:sticky lg:top-0">
          <div className="space-y-2 border-b border-line p-3">
            <div className="relative"><Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
              <input className="input pl-8" placeholder="Search name or MRN" aria-label="Search the review queue" value={search} onChange={(e) => setSearch(e.target.value)} /></div>
            <div className="grid grid-cols-2 gap-2">
              <Select label="Tier" value={tier} onChange={setTier} placeholder="Any tier" options={TIERS.map((t) => ({ value: t, label: TIER_LABEL[t] }))} />
              <Select label="Department" value={department} onChange={setDepartment} placeholder="Any dept" options={(reference?.departments ?? []).map((d) => ({ value: d.name, label: d.name }))} />
            </div>
          </div>
          {queue.isError && !queue.data ? <ErrorState error={queue.error} onRetry={() => void queue.refetch()} compact /> : !queue.data ? <div className="p-3"><SkeletonRows rows={7} height={58} /></div> : items.length === 0 ? (
            <EmptyState icon={<ShieldCheck size={22} aria-hidden />} title={status === 'pending' ? 'Queue clear' : 'Nothing here'} body={status === 'pending' ? 'No drafts are waiting for a decision with these filters.' : 'No reviewed encounters match.'} />
          ) : (
            <ul className="m-0 max-h-[calc(100vh-330px)] list-none overflow-y-auto p-1.5" aria-label="Review queue">
              {items.map((i) => (
                <li key={i.encounter_id}>
                  <button type="button" onClick={() => pick(i.encounter_id)} aria-current={selected?.encounter_id === i.encounter_id}
                    className={cx('w-full rounded-[10px] px-2.5 py-2 text-left transition-colors', selected?.encounter_id === i.encounter_id ? 'bg-accent-soft' : 'hover:bg-surface-2')}>
                    <div className="flex items-center justify-between gap-2"><span className="truncate text-[13.5px] font-semibold">{i.patient.name}</span><TierBadge tier={i.risk.effective_tier} score={i.risk.risk_score} size="sm" /></div>
                    <div className="truncate text-[12px] text-ink-2">{i.encounter.department} · {i.diagnoses[0]?.description ?? 'No diagnosis'}</div>
                    <div className="mt-1 flex flex-wrap items-center gap-1">
                      {i.pending.length > 0 ? i.pending.map((p) => <span key={`${p.target_type}${p.target_id}`} className="chip !py-0 !text-[10.5px]">{p.target_type === 'risk_flag' ? 'Flag' : p.target_type === 'plan' ? 'Plan' : 'Summary'}</span>) : <span className="chip !py-0 !text-[10.5px]">Reviewed</span>}
                      {i.waiting_hours !== null && <span className="ml-auto text-[11px] text-ink-3 num">{hours(i.waiting_hours)}</span>}
                      {!i.can_review && <Lock size={11} className="text-ink-3" aria-label="Your role cannot review this" />}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <div className="min-w-0">
          {selected ? <ReviewDetail key={selected.encounter_id} item={selected} /> : queue.data ? (
            <Card><EmptyState icon={<ClipboardCheck size={24} aria-hidden />} title="Select a patient to review" body="The queue is ordered by worklist priority, so the most urgent sign-offs come first." /></Card>
          ) : <SkeletonRows rows={4} height={140} />}
        </div>
      </div>
    </div>
  );
}
