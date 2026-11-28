import type { ReactNode } from 'react';
import { CalendarDays, Pill, Target, TriangleAlert } from 'lucide-react';
import type { DischargeSummary, Intervention, InterventionPlan, MedicationReview } from '../types/api';
import { fmtDate, fmtDateTime, humanize } from '../lib/format';
import { Badge, Callout, ModeBadge, cx } from './ui';
import { InterventionStatusBadge, PlanStatusBadge, PriorityBadge, SummaryStatusBadge } from './risk';
import { CitationList, Markdown } from './Markdown';
import { CriticPanel } from './AgentTrace';

export function dueText(iv: Pick<Intervention, 'due_in_days' | 'due_date'>): string {
  const rel = iv.due_in_days <= 0 ? 'Before discharge' : `Day ${iv.due_in_days} after discharge`;
  return iv.due_date ? `${rel} (${fmtDate(iv.due_date)})` : rel;
}

export function InterventionCard({ iv, actions }: { iv: Intervention; actions?: ReactNode }) {
  const dead = iv.status === 'rejected' || iv.status === 'cancelled';
  return (
    <li className={cx('rounded-xl border border-line bg-surface p-3.5', dead && 'opacity-60')}>
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className={cx('text-[14px] font-semibold leading-snug', dead && 'line-through')}>{iv.title}</div>
          <p className="mt-0.5 text-[13px] text-ink-2">{iv.description}</p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5"><PriorityBadge priority={iv.priority} /><InterventionStatusBadge status={iv.status} /></div>
      </div>
      {iv.rationale && <div className="mt-2 rounded-lg bg-surface-2 px-3 py-2 text-[12.5px]"><span className="eyebrow mr-1.5">Why</span><Markdown className="inline [&>p]:inline" text={iv.rationale} citations={iv.citations} /></div>}
      <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[12px]">
        <span className="chip">{humanize(iv.owner_role)}{iv.assigned_to ? `: ${iv.assigned_to.name}` : ''}</span>
        <span className="chip"><CalendarDays size={10} aria-hidden />{dueText(iv)}</span>
        {iv.tasks_total > 0 && <span className="chip num">{iv.tasks_completed} of {iv.tasks_total} tasks done</span>}
        {iv.source === 'clinician' && <Badge tone="info">Added by clinician</Badge>}
        {iv.linked_drivers.map((d) => <span key={d} className="chip" title="Risk driver or flag this intervention addresses">{humanize(d)}</span>)}
        {actions && <span className="ml-auto flex flex-wrap gap-1.5">{actions}</span>}
      </div>
      {iv.outcome_notes && <p className="mt-2 text-[12.5px] text-ink-2">Outcome: {iv.outcome_notes}</p>}
    </li>
  );
}

export function MedicationReviewPanel({ review }: { review: MedicationReview }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2"><span className="eyebrow inline-flex items-center gap-1"><Pill size={12} aria-hidden /> Medication safety review</span>
        {review.reconciliation_required && <Badge tone="warn" icon={<TriangleAlert size={10} aria-hidden />}>Reconciliation required</Badge>}</div>
      <p className="m-0 text-[13px] text-ink-2">{review.summary}</p>
      {review.findings.map((f, i) => (
        <div key={i} className="rounded-lg border border-line px-3 py-2 text-[12.5px]">
          <div className="flex flex-wrap items-center gap-1.5"><Badge tone={f.severity === 'warning' ? 'serious' : f.severity === 'caution' ? 'warn' : 'neutral'}>{humanize(f.severity)}</Badge><span className="font-semibold">{f.medication}</span></div>
          <div className="mt-1">{f.issue}</div>
          <div className="text-ink-2">Recommendation: <Markdown className="inline [&>p]:inline" text={f.recommendation} citations={f.citations} /></div>
        </div>
      ))}
    </div>
  );
}

/** Read-only plan body shared by Patient 360 and the review screen. */
export function PlanView({ plan, interventionActions, hideInterventions }: { plan: InterventionPlan; interventionActions?: (iv: Intervention) => ReactNode; hideInterventions?: boolean }) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-1.5">
        <PlanStatusBadge status={plan.status} />
        <span className="chip num">Version {plan.version}</span>
        <span className="chip">{plan.source === 'agents' ? 'AI care team' : plan.source === 'rules' ? 'Rules engine' : 'Manual'}</span>
        <ModeBadge mode={plan.mode} model={plan.model} />
        {plan.is_active && <Badge tone="good">In force</Badge>}
        <span className="text-[11.5px] text-ink-3 num">Drafted {fmtDateTime(plan.created_at)}{plan.created_by ? ` by ${plan.created_by.name}` : ''}</span>
      </div>
      {plan.reviewed_by && (
        <Callout tone={plan.status === 'rejected' ? 'critical' : 'good'} title={`${humanize(plan.status)} by ${plan.reviewed_by.name} on ${fmtDateTime(plan.reviewed_at)}`}>{plan.review_notes || 'No notes recorded.'}</Callout>
      )}
      <p className="display m-0 text-[17px] leading-snug text-ink">{plan.summary}</p>
      {plan.risk_narrative && <div><div className="eyebrow mb-1">Risk narrative</div><Markdown text={plan.risk_narrative} citations={plan.citations} className="text-[13.5px] text-ink-2" /></div>}
      {plan.rationale && <div><div className="eyebrow mb-1">Rationale</div><Markdown text={plan.rationale} citations={plan.citations} className="text-[13.5px] text-ink-2" /></div>}
      {plan.goals.length > 0 && (
        <div><div className="eyebrow mb-1.5">Goals</div>
          <ul className="m-0 grid list-none gap-1.5 p-0 sm:grid-cols-2">{plan.goals.map((g) => <li key={g} className="flex items-start gap-2 rounded-lg bg-surface-2 px-3 py-2 text-[13px]"><Target size={14} className="mt-0.5 shrink-0 text-accent-text" aria-hidden />{g}</li>)}</ul></div>
      )}
      {!hideInterventions && (
        <div><div className="eyebrow mb-1.5">Interventions ({plan.interventions.length})</div>
          {plan.interventions.length === 0 ? <p className="text-[13px] text-ink-3">This plan has no interventions.</p> : (
            <ul className="m-0 list-none space-y-2 p-0">{plan.interventions.map((iv) => <InterventionCard key={iv.id} iv={iv} actions={interventionActions?.(iv)} />)}</ul>)}
        </div>
      )}
      {plan.medication_review && <MedicationReviewPanel review={plan.medication_review} />}
      {plan.critic && <div><div className="eyebrow mb-1.5">Automated safety check before clinician review</div><CriticPanel critic={plan.critic} /></div>}
      <CitationList citations={plan.citations} title="Evidence retrieved for this plan" />
    </div>
  );
}

/** Patient-facing document rendering of a discharge summary. */
export function SummaryDocument({ summary, className }: { summary: DischargeSummary; className?: string }) {
  const c = summary.content;
  const draft = summary.status !== 'approved';
  return (
    <div className={cx('relative overflow-hidden rounded-xl border border-line bg-surface px-6 py-6', className)} lang={c.language}>
      {draft && <div className="pointer-events-none absolute inset-0 flex items-center justify-center" aria-hidden><span className="display -rotate-[24deg] select-none text-[84px] font-semibold uppercase tracking-widest opacity-[0.07]">{summary.status === 'draft' ? 'Draft' : humanize(summary.status)}</span></div>}
      <div className="relative">
        <div className="no-print mb-3 flex flex-wrap items-center gap-1.5">
          <SummaryStatusBadge status={summary.status} /><span className="chip">{c.language_name}</span><span className="chip">{humanize(c.reading_level)} reading level</span>
          <ModeBadge mode={c.mode} model={c.model} />
          {c.translation_method !== 'none' && <span className="chip" title="How the non-English text was produced">{c.translation_method === 'llm' ? 'Translated by LLM' : 'Pre-translated phrasebook'}</span>}
          {summary.edited && <Badge tone="info">Edited by a human</Badge>}
        </div>
        <h2 className="text-[26px] font-semibold leading-tight">{c.title}</h2>
        <p className="mt-2 text-[15px]">{c.greeting}</p>
        {c.sections.map((s) => (
          <section key={s.key} className={cx('mt-5', s.key === 'warning_signs' && 'rounded-xl px-4 py-3')} style={s.key === 'warning_signs' ? { background: 'var(--tier-critical-bg)', color: 'var(--tier-critical-ink)' } : undefined}>
            <h3 className="flex items-center gap-2 text-[18px] font-semibold">{s.key === 'warning_signs' && <TriangleAlert size={17} aria-hidden />}{s.heading}</h3>
            {s.body && <p className="mt-1 whitespace-pre-line text-[14.5px] leading-relaxed">{s.body}</p>}
            {s.items.length > 0 && <ul className="mt-1.5 list-disc space-y-1 pl-5 text-[14.5px] leading-relaxed">{s.items.map((it, i) => <li key={i}>{it}</li>)}</ul>}
            {s.key === 'medications' && c.medications.length > 0 && (
              <table className="mt-2 w-full border-collapse text-[14px]">
                <tbody>{c.medications.map((m) => (
                  <tr key={m.name} className="border-t border-line align-top"><th scope="row" className="w-[150px] py-2 pr-3 text-left font-semibold" lang="en">{m.name}
                    <div className="text-[11.5px] font-normal text-ink-3" lang="en">{m.status === 'Up' ? 'dose increased' : m.status === 'Down' ? 'dose decreased' : 'no change'}</div></th><td className="py-2">{m.instruction}</td></tr>
                ))}</tbody>
              </table>
            )}
          </section>
        ))}
        <p className="mt-6 border-t border-line pt-3 text-[12.5px] italic text-ink-2">{c.disclaimer}</p>
      </div>
    </div>
  );
}
