import { useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { ArrowLeft, Check, ClipboardCheck, Clock, History, Mail, MessageSquare, Phone, RefreshCw, TriangleAlert, X } from 'lucide-react';
import type { EncounterDetail, EncounterOutcome } from '../../types/api';
import { api } from '../../lib/api';
import { LANGUAGE_NAMES, fmtDate, fmtDateTime, humanize, pct, relTime, todayISO } from '../../lib/format';
import { useSession } from '../../lib/session';
import { Badge, Button, Callout, Card, Drawer, EmptyState, ErrorState, Field, Modal, QueryView, Skeleton, SkeletonRows, Tabs, useToast } from '../../components/ui';
import { DriverWaterfall, RiskGauge, RiskReviewBadge, TierBadge } from '../../components/risk';
import { ChatPanel } from '../../components/ChatPanel';
import { useRefresh } from '../../components/followup';
import { WhatIfTab } from './WhatIfTab';
import { AgentTab, PlanTab } from './PlanTab';
import { SummaryTab } from './SummaryTab';
import { FollowupTab } from './FollowupTab';

type TabKey = 'overview' | 'whatif' | 'plan' | 'agents' | 'summary' | 'followup' | 'timeline';

const FLAG_LABEL: Record<string, string> = {
  lives_alone: 'Lives alone', no_caregiver: 'No caregiver', transport_barrier: 'Transport barrier', non_english_speaker: 'Prefers a non-English language', polypharmacy: 'Polypharmacy (15+ medications)',
  ama_discharge: 'Left against medical advice', elderly: 'Age 75 or older', frequent_admissions: 'Frequent admissions', frequent_ed: 'Frequent emergency visits', on_insulin: 'On insulin',
  poor_glycemic_control: 'Poor glycaemic control', long_stay: 'Long stay (7+ days)', discharged_home: 'Going home',
};

function Overview({ d }: { d: EncounterDetail }) {
  const { features: f, risk } = d;
  const history = useQuery({ queryKey: ['risk-history', d.encounter.id], queryFn: () => api.riskHistory(d.encounter.id) });
  const flags = Object.entries(d.flags).filter(([, v]) => v);
  const util: [string, number | string][] = [['Prior inpatient admissions', f.number_inpatient], ['Emergency visits', f.number_emergency], ['Outpatient visits', f.number_outpatient],
    ['Length of stay', `${f.time_in_hospital} d`], ['Lab procedures', f.num_lab_procedures], ['Procedures', f.num_procedures], ['Medications given', f.num_medications], ['Diagnoses on record', f.number_diagnoses]];
  return (
    <div className="grid gap-4 xl:grid-cols-3">
      <div className="space-y-4">
        <Card title="Readmission risk" subtitle={risk ? `Model ${risk.model_version} · scored ${relTime(risk.created_at)}` : undefined}>
          {!risk ? <Callout tone="warn" title="Not scored">The risk model is unavailable, so this encounter has no score yet.</Callout> : (
            <>
              <RiskGauge probability={risk.probability} percentile={risk.percentile} tier={risk.tier} baseline={risk.baseline_probability} />
              <div className="mt-4 space-y-2 border-t border-line pt-3 text-[12.5px]">
                <div className="flex flex-wrap items-center gap-1.5"><RiskReviewBadge status={risk.review_status} />
                  {risk.effective_tier !== risk.tier && <span className="inline-flex items-center gap-1">Effective tier <TierBadge tier={risk.effective_tier} size="sm" overridden /></span>}</div>
                {risk.reviewed_by && <p className="m-0 text-ink-2">Reviewed by {risk.reviewed_by.name}, {fmtDateTime(risk.reviewed_at)}{risk.review_notes ? `: "${risk.review_notes}"` : ''}</p>}
                {risk.review_required && risk.review_status === 'pending' && <Callout tone="warn">High and critical flags stay provisional until a clinician confirms, overrides or dismisses them.</Callout>}
                <p className="m-0 text-ink-3">A percentile of {risk.percentile.toFixed(0)} means this patient scores above {risk.percentile.toFixed(0)}% of patients in the validation set. The score supports, and never replaces, clinical judgement.</p>
              </div>
            </>
          )}
        </Card>
        <Card title="Care context" subtitle="Derived flags used by the intervention rules">
          {flags.length === 0 ? <p className="text-[13px] text-ink-3">No context flags are raised.</p> : <div className="flex flex-wrap gap-1.5">{flags.map(([k]) => <span key={k} className="chip">{FLAG_LABEL[k] ?? humanize(k)}</span>)}</div>}
          <p className="mt-3 text-[11.5px] text-ink-3">Social screening flags are synthetic and are not model inputs.</p>
        </Card>
        <Card title="Score history">
          <QueryView query={history} skeleton={<SkeletonRows rows={2} height={32} />} compact>
            {(h) => (
              <ul className="m-0 list-none space-y-1.5 p-0 text-[12.5px]">
                {h.map((a) => <li key={a.id} className="flex items-center justify-between gap-2"><span className="text-ink-2 num">{fmtDateTime(a.created_at)} · {humanize(a.trigger)}</span><TierBadge tier={a.tier} score={a.risk_score} size="sm" /></li>)}
              </ul>
            )}
          </QueryView>
        </Card>
      </div>

      <div className="space-y-4 xl:col-span-2">
        <Card title="Why this score" subtitle="Each factor's signed contribution to this patient's risk, compared with the average patient">
          {risk ? <DriverWaterfall drivers={risk.drivers} /> : <p className="text-[13px] text-ink-3">Drivers appear once the patient is scored.</p>}
        </Card>
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Diagnoses">
            {d.diagnoses.length === 0 ? <p className="text-[13px] text-ink-3">No diagnosis codes recorded.</p> : (
              <ul className="m-0 list-none space-y-2 p-0">{d.diagnoses.map((x) => (
                <li key={x.position} className="flex items-start gap-2.5 text-[13px]"><span className="chip num mt-0.5">{x.position === 1 ? 'Primary' : `#${x.position}`}</span>
                  <span><span className="font-semibold">{x.description}</span><span className="block text-[12px] text-ink-3">ICD-9 {x.code} · {x.group}</span></span></li>))}</ul>
            )}
          </Card>
          <Card title="Diabetes medications" subtitle={`${f.num_medications} medications given in total this stay`}>
            {d.medications.length === 0 ? <p className="text-[13px] text-ink-3">No diabetes medication recorded.</p> : (
              <ul className="m-0 list-none space-y-2 p-0">{d.medications.map((m) => (
                <li key={m.name} className="flex items-center justify-between gap-2 text-[13px]"><span><span className="font-semibold">{m.name}</span><span className="block text-[12px] text-ink-3">{m.drug_class}</span></span>
                  <Badge tone={m.status === 'Steady' ? 'neutral' : 'warn'}>{m.status === 'Up' ? '▲ ' : m.status === 'Down' ? '▼ ' : ''}{m.change_text}</Badge></li>))}</ul>
            )}
            <div className="mt-3 flex flex-wrap gap-1.5 border-t border-line pt-3 text-[12px]">
              <span className="chip">A1C {f.a1c_result === 'NotMeasured' ? 'not measured' : f.a1c_result}</span><span className="chip">Glucose {f.max_glu_serum === 'NotMeasured' ? 'not measured' : f.max_glu_serum}</span>
              {f.med_change && <span className="chip">Regimen changed this stay</span>}
            </div>
          </Card>
        </div>
        <Card title="Utilisation and stay">
          <dl className="m-0 grid grid-cols-2 gap-3 md:grid-cols-4">{util.map(([l, v]) => <div key={l} className="rounded-xl bg-surface-2 px-3 py-2.5"><dd className="display num m-0 text-[22px] font-semibold leading-none">{v}</dd><dt className="mt-1 text-[11.5px] text-ink-3">{l}</dt></div>)}</dl>
          <dl className="m-0 mt-4 grid grid-cols-1 gap-x-6 gap-y-1.5 text-[13px] sm:grid-cols-2">
            {[['Admission type', d.encounter.admission_type], ['Admission source', d.encounter.admission_source], ['Discharge destination', d.encounter.discharge_disposition], ['Payer', d.encounter.payer], ['Specialty', d.encounter.medical_specialty], ['Attending clinician', d.encounter.clinician?.name ?? 'Not assigned']].map(([l, v]) => (
              <div key={l} className="flex justify-between gap-3 border-b border-line py-1"><dt className="text-ink-3">{l}</dt><dd className="m-0 text-right font-medium">{v}</dd></div>))}
          </dl>
        </Card>
        {d.other_encounters.length > 0 && (
          <Card title="Other encounters for this patient" flush>
            <table className="table"><thead><tr><th>Admitted</th><th>Department</th><th>Diagnosis</th><th>Risk</th><th>Outcome</th></tr></thead><tbody>
              {d.other_encounters.map((e) => <tr key={e.encounter_id}><td><Link className="font-semibold hover:underline" to={`/encounters/${e.encounter_id}`}>{fmtDate(e.admit_date)}</Link></td><td>{e.department}</td><td>{e.primary_diagnosis}</td>
                <td>{e.risk ? <TierBadge tier={e.risk.effective_tier} score={e.risk.risk_score} size="sm" /> : 'n/a'}</td><td>{humanize(e.outcome)}</td></tr>)}
            </tbody></table>
          </Card>
        )}
      </div>
    </div>
  );
}

function Timeline({ encounterId }: { encounterId: number }) {
  const q = useQuery({ queryKey: ['timeline', encounterId], queryFn: () => api.timeline(encounterId) });
  return (
    <Card title="Activity and audit trail" subtitle="Every score, draft, review decision, task and message for this encounter, newest first">
      <QueryView query={q}>
        {(events) => events.length === 0 ? <EmptyState icon={<History size={22} aria-hidden />} title="No activity yet" /> : (
          <ol className="m-0 list-none p-0">
            {events.map((e) => (
              <li key={e.id} className="relative flex gap-3 pb-4 last:pb-0">
                <span className="absolute bottom-0 left-[5px] top-4 w-px bg-line" aria-hidden />
                <span className="relative z-[1] mt-1.5 h-[11px] w-[11px] shrink-0 rounded-full border-2 border-surface" style={{ background: e.action.endsWith('reviewed') ? 'var(--tier-low)' : e.actor_role === 'system' ? 'var(--ink-3)' : 'var(--accent)' }} aria-hidden />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline gap-x-2"><span className="text-[13.5px] font-semibold">{e.title}</span><span className="chip">{e.action}</span></div>
                  {e.description && <p className="m-0 text-[13px] text-ink-2">{e.description}</p>}
                  <div className="text-[11.5px] text-ink-3 num">{fmtDateTime(e.at)} · {e.actor_name} ({humanize(e.actor_role)})</div>
                </div>
              </li>
            ))}
          </ol>
        )}
      </QueryView>
    </Card>
  );
}

function OutcomeDialog({ d, open, onClose }: { d: EncounterDetail; open: boolean; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const [outcome, setOutcome] = useState<Exclude<EncounterOutcome, 'unknown'>>('not_readmitted');
  const [date, setDate] = useState(todayISO());
  const [notes, setNotes] = useState('');
  const save = useMutation({
    mutationFn: () => api.recordOutcome(d.encounter.id, { outcome, readmitted_at: outcome === 'readmitted_30d' ? date : undefined, notes: notes.trim() || undefined }),
    onSuccess: () => { toast.success('30-day outcome recorded'); refresh(); onClose(); }, onError: (e) => toast.error('Could not record the outcome', e),
  });
  return (
    <Modal open={open} onClose={onClose} title="Record 30-day outcome" subtitle={d.patient.name} footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" loading={save.isPending} onClick={() => save.mutate()}>Record outcome</Button></>}>
      <div className="space-y-3">
        <Field label="Outcome"><select className="input" value={outcome} onChange={(e) => setOutcome(e.target.value as typeof outcome)}><option value="not_readmitted">Not readmitted within 30 days</option><option value="readmitted_30d">Readmitted within 30 days</option></select></Field>
        {outcome === 'readmitted_30d' && <Field label="Readmission date"><input type="date" className="input" value={date} max={todayISO()} onChange={(e) => setDate(e.target.value)} /></Field>}
        <Field label="Notes"><textarea className="input" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
        <Callout>Recording an outcome closes the follow-up window and cancels the remaining open tasks.</Callout>
      </div>
    </Modal>
  );
}

export default function EncounterPage() {
  const { id } = useParams();
  const encounterId = Number(id);
  const [sp, setSp] = useSearchParams();
  const tab = (sp.get('tab') as TabKey) || 'overview';
  const setTab = (t: TabKey) => setSp(t === 'overview' ? {} : { tab: t }, { replace: true });
  const { reference } = useSession();
  const toast = useToast();
  const refresh = useRefresh();
  const [chat, setChat] = useState(false);
  const [outcomeOpen, setOutcomeOpen] = useState(false);
  const [confirmDischarge, setConfirmDischarge] = useState(false);
  const q = useQuery({ queryKey: ['encounter', encounterId], queryFn: () => api.encounter(encounterId), enabled: Number.isFinite(encounterId) });
  useEffect(() => { setChat(false); }, [encounterId]);

  const rescore = useMutation({ mutationFn: () => api.rescore(encounterId), onSuccess: (r) => { toast.success('Patient re-scored', `Risk ${pct(r.probability, 0)}, ${r.tier} tier.`); refresh(); }, onError: (e) => toast.error('Re-scoring failed', e) });
  const discharge = useMutation({ mutationFn: () => api.discharge(encounterId), onSuccess: () => { toast.success('Patient discharged', 'Follow-up due dates now count from today.'); setConfirmDischarge(false); refresh(); }, onError: (e) => toast.error('Could not discharge', e) });
  const assign = useMutation({ mutationFn: (cid: number | null) => api.updateEncounter(encounterId, { coordinator_id: cid }), onSuccess: () => { toast.success('Coordinator updated'); refresh(); }, onError: (e) => toast.error('Could not assign', e) });

  if (!Number.isFinite(encounterId)) return <ErrorState error={new Error('This patient link is not valid.')} />;
  if (q.isError && !q.data) return <Card><ErrorState error={q.error} onRetry={() => void q.refetch()} /></Card>;
  if (!q.data) return <div className="space-y-4"><Skeleton style={{ height: 150 }} /><Skeleton style={{ height: 420 }} /></div>;
  const d = q.data;
  const { patient: p, encounter: e, risk } = d;
  const openTasks = d.tasks.filter((t) => t.status === 'pending' || t.status === 'in_progress');
  const coordinators = (reference?.users ?? []).filter((u) => u.role === 'coordinator');

  return (
    <div>
      <Link to="/worklist" className="mb-3 inline-flex items-center gap-1 text-[12.5px] font-semibold text-ink-3 hover:text-ink"><ArrowLeft size={13} aria-hidden /> Worklist</Link>
      <section className="card mb-4 px-5 py-4" aria-label="Patient header">
        <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
          <div className="min-w-[240px] flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-[28px] font-semibold leading-tight">{p.name}</h1>
              {risk && <TierBadge tier={risk.effective_tier} score={risk.risk_score} size="lg" overridden={risk.effective_tier !== risk.tier} />}
              <Badge tone={e.status === 'inpatient' ? 'info' : 'neutral'}>{e.status === 'inpatient' ? 'Inpatient' : `Discharged, day ${e.days_since_discharge ?? 0}`}</Badge>
              {e.outcome === 'readmitted_30d' && <Badge tone="critical" icon={<TriangleAlert size={10} aria-hidden />}>Readmitted {fmtDate(e.readmitted_at)}</Badge>}
              {e.outcome === 'not_readmitted' && <Badge tone="good" icon={<Check size={10} aria-hidden />}>Not readmitted</Badge>}
            </div>
            <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[13px] text-ink-2">
              <span className="num">{p.mrn}</span><span>{p.age} years, {p.gender}</span><span>{e.department}</span><span>{d.diagnoses[0]?.description ?? 'No primary diagnosis'}</span><span>Prefers {LANGUAGE_NAMES[p.preferred_language]}</span>
            </div>
            <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[12.5px] text-ink-3 num">
              <span>Admitted {fmtDate(e.admit_date)} · {e.length_of_stay} d stay</span>
              <span>{e.discharge_date ? `Discharged ${fmtDate(e.discharge_date)} · window ends ${fmtDate(e.followup_window_ends)}` : `Expected discharge ${fmtDate(e.expected_discharge_date)}`}</span>
              <span className="inline-flex items-center gap-1"><Phone size={11} aria-hidden />{p.phone}</span><span className="inline-flex items-center gap-1"><Mail size={11} aria-hidden />{p.email}</span><span>(synthetic contacts)</span>
            </div>
          </div>
          <div className="flex flex-col items-end gap-2">
            <div className="flex flex-wrap justify-end gap-1.5">
              <Button icon={<MessageSquare size={14} aria-hidden />} onClick={() => setChat(true)}>Ask assistant</Button>
              <Button icon={<RefreshCw size={14} aria-hidden />} loading={rescore.isPending} onClick={() => rescore.mutate()}>Re-score</Button>
              {e.status === 'inpatient' ? <Button variant="primary" onClick={() => setConfirmDischarge(true)}>Discharge</Button>
                : e.outcome === 'unknown' && <Button onClick={() => setOutcomeOpen(true)}>Record outcome</Button>}
            </div>
            <label className="flex items-center gap-2 text-[12px] text-ink-3">Coordinator
              <select className="input !w-[170px] !py-1 text-[12.5px]" value={e.coordinator?.id ?? ''} disabled={assign.isPending} onChange={(ev) => assign.mutate(ev.target.value ? Number(ev.target.value) : null)}>
                <option value="">Unassigned</option>{coordinators.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
          </div>
        </div>
        {d.pending_reviews.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl px-3.5 py-2.5 text-[13px]" style={{ background: 'var(--tier-moderate-bg)', color: 'var(--tier-moderate-ink)' }} role="status">
            <Clock size={14} aria-hidden /><span className="font-semibold">Awaiting clinician review:</span>{d.pending_reviews.map((r) => r.label).join(', ')}.
            <span>AI output stays a draft until a clinician signs off.</span>
            <Link to={`/review?encounter=${e.id}`} className="btn btn-secondary btn-sm ml-auto"><ClipboardCheck size={13} aria-hidden /> Open review</Link>
          </div>
        )}
      </section>

      <Tabs label="Patient sections" value={tab} onChange={setTab} tabs={[
        { value: 'overview', label: 'Overview' }, { value: 'whatif', label: 'What-if simulator' }, { value: 'plan', label: 'Care plan', count: d.plan?.interventions.length },
        { value: 'agents', label: 'AI care team' }, { value: 'summary', label: 'Discharge summary', count: d.discharge_summaries.length },
        { value: 'followup', label: 'Follow-ups and reminders', count: openTasks.length }, { value: 'timeline', label: 'Timeline' },
      ]} />
      <div className="mt-4" role="tabpanel">
        {tab === 'overview' && <Overview d={d} />}
        {tab === 'whatif' && <WhatIfTab d={d} />}
        {tab === 'plan' && <PlanTab d={d} onRunAgents={() => setTab('agents')} />}
        {tab === 'agents' && <AgentTab d={d} onOpenTab={(t) => setTab(t)} />}
        {tab === 'summary' && <SummaryTab d={d} />}
        {tab === 'followup' && <FollowupTab d={d} />}
        {tab === 'timeline' && <Timeline encounterId={e.id} />}
      </div>

      <Drawer open={chat} onClose={() => setChat(false)} title="Care assistant" subtitle={`Scoped to ${p.name} · answers cite the knowledge base`} width={520}>
        <ChatPanel encounterId={e.id} patientName={p.name} className="h-full" />
      </Drawer>
      <OutcomeDialog d={d} open={outcomeOpen} onClose={() => setOutcomeOpen(false)} />
      <Modal open={confirmDischarge} onClose={() => setConfirmDischarge(false)} title={`Discharge ${p.name}?`} subtitle="Sets the discharge date to today"
        footer={<><Button variant="ghost" icon={<X size={13} aria-hidden />} onClick={() => setConfirmDischarge(false)}>Cancel</Button><Button variant="primary" loading={discharge.isPending} onClick={() => discharge.mutate()}>Confirm discharge</Button></>}>
        <p className="m-0 text-[13.5px] text-ink-2">The 30-day follow-up window starts today and follow-up tasks that were scheduled against the expected date are re-dated.</p>
        {d.pending_reviews.length > 0 && <Callout tone="warn" className="mt-3" title="Unreviewed drafts">{d.pending_reviews.map((r) => r.label).join(', ')} still await a clinician. Only approved plans create follow-up tasks.</Callout>}
      </Modal>
    </div>
  );
}
