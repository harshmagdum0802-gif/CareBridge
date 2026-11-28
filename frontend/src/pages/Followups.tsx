import { useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query';
import { Bell, CalendarDays, Check, Clock, ListChecks, Search, TriangleAlert } from 'lucide-react';
import type { FollowupTask, RiskTier } from '../types/api';
import { api } from '../lib/api';
import { TIERS, TIER_LABEL, fmtDateTime, humanize, pct } from '../lib/format';
import { useSession } from '../lib/session';
import { Avatar, Button, Card, EmptyState, ErrorState, PageHeader, Segmented, Select, Skeleton, SkeletonRows, cx, useDebounced, useToast } from '../components/ui';
import { KpiTile } from '../components/charts';
import { OutcomeModal, ReminderComposer, TaskCard, useRefresh } from '../components/followup';
import { TaskStatusBadge, TierBadge } from '../components/risk';

type ColKey = 'overdue' | 'today' | 'upcoming' | 'in_progress' | 'completed' | 'missed';
const COLS: { key: ColKey; label: string; hint: string; tone?: string }[] = [
  { key: 'overdue', label: 'Overdue', hint: 'Open and past due', tone: 'var(--tier-critical)' },
  { key: 'today', label: 'Due today', hint: 'Not yet started' },
  { key: 'upcoming', label: 'Upcoming', hint: 'Due later' },
  { key: 'in_progress', label: 'In progress', hint: 'Started, on time' },
  { key: 'completed', label: 'Completed', hint: 'Most recent' },
  { key: 'missed', label: 'Missed', hint: 'Most recent' },
];

function column(t: FollowupTask): ColKey {
  if (t.status === 'completed') return 'completed';
  if (t.status === 'missed' || t.status === 'cancelled') return 'missed';
  if (t.is_overdue) return 'overdue';
  if (t.status === 'in_progress') return 'in_progress';
  return new Date(t.due_at).toDateString() === new Date().toDateString() ? 'today' : 'upcoming';
}

export default function Followups() {
  const [sp] = useSearchParams();
  const { reference, user, persona } = useSession();
  const toast = useToast();
  const refresh = useRefresh();
  const [view, setView] = useState<'board' | 'table'>('board');
  const [assigned, setAssigned] = useState(persona === 'coordinator' ? '' : '');
  const [tier, setTier] = useState<RiskTier | ''>('');
  const [department, setDepartment] = useState('');
  const [overdueOnly, setOverdueOnly] = useState(sp.get('view') === 'overdue');
  const [search, setSearch] = useState('');
  const [outcomeFor, setOutcomeFor] = useState<FollowupTask | null>(null);
  const [remindFor, setRemindFor] = useState<FollowupTask | null>(null);
  const q = useDebounced(search.trim());
  const base = { assigned_to: assigned, tier, department, q };

  const open = useQuery({ queryKey: ['followups', 'open', base, overdueOnly], queryFn: () => api.followups({ ...base, status: 'pending,in_progress', overdue: overdueOnly ? 'true' : undefined, sort: 'due_at', order: 'asc', page_size: 200 }), placeholderData: keepPreviousData });
  const closed = useQuery({ queryKey: ['followups', 'closed', base], queryFn: () => api.followups({ ...base, status: 'completed,missed', sort: 'due_at', order: 'desc', page_size: 40 }), placeholderData: keepPreviousData, enabled: !overdueOnly });
  const summary = open.data?.summary;
  const runDue = useMutation({ mutationFn: () => api.runDueReminders(48), onSuccess: (r) => { toast.success(`${r.generated} reminder draft${r.generated === 1 ? '' : 's'} created`, `${r.skipped} tasks already had one. Drafts wait in the reminder centre for a person to send.`); refresh(); }, onError: (e) => toast.error('Could not draft reminders', e) });

  const tasks = useMemo(() => [...(open.data?.items ?? []), ...(overdueOnly ? [] : closed.data?.items ?? [])], [open.data, closed.data, overdueOnly]);
  const byCol = useMemo(() => {
    const m: Record<ColKey, FollowupTask[]> = { overdue: [], today: [], upcoming: [], in_progress: [], completed: [], missed: [] };
    tasks.forEach((t) => m[column(t)].push(t));
    return m;
  }, [tasks]);
  const staff = (reference?.users ?? []).filter((u) => u.role !== 'admin');

  return (
    <div>
      <PageHeader eyebrow="Post-discharge" title="Follow-up tracker" description="Calls, visits and checks created from approved care plans. Log what happened, escalate to the clinician, or draft a reminder in the patient's language."
        actions={<><Link to="/reminders" className="btn btn-secondary"><Bell size={14} aria-hidden /> Reminder centre</Link>
          <Button variant="primary" loading={runDue.isPending} onClick={() => runDue.mutate()} icon={<Bell size={14} aria-hidden />} title="Create draft reminders for open tasks due in the next 48 hours">Draft due reminders</Button></>} />

      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-5">
        {!summary ? Array.from({ length: 5 }, (_, i) => <Skeleton key={i} style={{ height: 96 }} />) : (
          <>
            <KpiTile label="Open tasks" value={summary.open} icon={<ListChecks size={15} aria-hidden />} sub={`${summary.by_status.in_progress ?? 0} in progress`} />
            <KpiTile label="Overdue" value={summary.overdue} icon={<TriangleAlert size={15} aria-hidden />} emphasis={summary.overdue > 0} onClick={() => setOverdueOnly((v) => !v)} sub={overdueOnly ? 'Showing overdue only. Select to clear.' : 'Select to show only these'} />
            <KpiTile label="Due today" value={summary.due_today} icon={<Clock size={15} aria-hidden />} sub={`${summary.due_this_week} due this week`} />
            <KpiTile label="Completed, 7 days" value={summary.completed_7d} icon={<Check size={15} aria-hidden />} sub={`${summary.missed_7d} missed`} />
            <KpiTile label="Completion rate" value={pct(summary.completion_rate_30d, 0)} icon={<CalendarDays size={15} aria-hidden />} sub="Completed versus missed, 30 days" />
          </>
        )}
      </div>

      <div className="card mb-4 flex flex-wrap items-center gap-2 px-4 py-3">
        <Segmented label="View" value={view} onChange={setView} options={[{ value: 'board', label: 'Board' }, { value: 'table', label: 'Table' }]} />
        <div className="relative min-w-[200px] flex-1"><Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
          <input className="input pl-8" placeholder="Search patient or task" aria-label="Search follow-up tasks" value={search} onChange={(e) => setSearch(e.target.value)} /></div>
        <Select label="Assigned to" className="w-[190px]" value={assigned} onChange={setAssigned} placeholder="Anyone" options={[...(user ? [{ value: 'me', label: `Me (${user.name})` }] : []), { value: 'none', label: 'Unassigned' }, ...staff.map((u) => ({ value: String(u.id), label: u.name }))]} />
        <Select label="Risk tier" className="w-[140px]" value={tier} onChange={setTier} placeholder="Any tier" options={TIERS.map((t) => ({ value: t, label: TIER_LABEL[t] }))} />
        <Select label="Department" className="w-[180px]" value={department} onChange={setDepartment} placeholder="All departments" options={(reference?.departments ?? []).map((d) => ({ value: d.name, label: d.name }))} />
        <label className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-2"><input type="checkbox" className="accent-[var(--accent)]" checked={overdueOnly} onChange={(e) => setOverdueOnly(e.target.checked)} /> Overdue only</label>
      </div>

      {open.isError && !open.data ? <Card><ErrorState error={open.error} onRetry={() => void open.refetch()} /></Card> : !open.data ? <SkeletonRows rows={5} height={90} /> : tasks.length === 0 ? (
        <Card><EmptyState icon={<ListChecks size={22} aria-hidden />} title="No follow-up tasks match" body="Tasks appear here when a clinician approves a care plan. Clear the filters to see everyone's work." /></Card>
      ) : view === 'board' ? (
        <div className={cx('grid gap-3 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6', open.isFetching && 'opacity-70')}>
          {COLS.filter((c) => !overdueOnly || c.key === 'overdue').map((c) => (
            <section key={c.key} className="flex min-w-0 flex-col rounded-2xl bg-surface-2 p-2.5" aria-label={`${c.label}: ${byCol[c.key].length} tasks`}>
              <header className="mb-2 flex items-center justify-between px-1">
                <h2 className="flex items-center gap-1.5 !font-sans text-[13px] font-bold">{c.tone && <span className="h-2 w-2 rounded-full" style={{ background: c.tone }} aria-hidden />}{c.label}</h2>
                <span className="chip num">{byCol[c.key].length}</span>
              </header>
              <div className="space-y-2">
                {byCol[c.key].slice(0, 25).map((t) => <TaskCard key={t.id} task={t} onOutcome={setOutcomeFor} onRemind={setRemindFor} />)}
                {byCol[c.key].length === 0 && <p className="px-1 py-4 text-center text-[12px] text-ink-3">{c.hint}: none</p>}
                {byCol[c.key].length > 25 && <p className="px-1 text-center text-[12px] text-ink-3">+{byCol[c.key].length - 25} more. Narrow the filters or use the table view.</p>}
              </div>
            </section>
          ))}
        </div>
      ) : (
        <Card flush>
          <div className="overflow-x-auto">
            <table className="table">
              <thead><tr><th>Task</th><th>Patient</th><th>Risk</th><th>Due</th><th>Status</th><th>Outcome</th><th>Owner</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {tasks.map((t) => {
                  const isOpen = t.status === 'pending' || t.status === 'in_progress';
                  return (
                    <tr key={t.id} className="row-hover">
                      <td className="max-w-[260px]"><div className="font-semibold">{t.title}</div><div className="text-[11.5px] text-ink-3">{humanize(t.channel)}{t.attempts > 0 ? ` · ${t.attempts} attempts` : ''}</div></td>
                      <td><Link to={`/encounters/${t.encounter_id}`} className="font-semibold hover:underline">{t.patient_name}</Link><div className="text-[11.5px] text-ink-3">{t.mrn} · {t.department}</div></td>
                      <td><TierBadge tier={t.effective_tier} size="sm" /></td>
                      <td className="num whitespace-nowrap">{fmtDateTime(t.due_at)}{t.is_overdue && <div className="text-[11.5px] font-semibold" style={{ color: 'var(--tier-critical-ink)' }}>{t.days_overdue} d overdue</div>}</td>
                      <td><TaskStatusBadge status={t.status} overdue={t.is_overdue} /></td>
                      <td className="max-w-[220px] text-[12.5px]">{t.outcome ? humanize(t.outcome) : <span className="text-ink-3">n/a</span>}{t.outcome_notes && <div className="line-clamp-2 text-[11.5px] text-ink-3">{t.outcome_notes}</div>}</td>
                      <td><span className="inline-flex items-center gap-1.5 text-[12.5px]"><Avatar user={t.assigned_to} size={22} />{t.assigned_to?.name ?? humanize(t.owner_role)}</span></td>
                      <td className="whitespace-nowrap text-right">{isOpen && <><Button size="sm" variant="ghost" onClick={() => setRemindFor(t)} icon={<Bell size={12} aria-hidden />}>Remind</Button><Button size="sm" variant="primary" onClick={() => setOutcomeFor(t)}>Log outcome</Button></>}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      <OutcomeModal task={outcomeFor} onClose={() => setOutcomeFor(null)} />
      <ReminderComposer open={remindFor !== null} onClose={() => setRemindFor(null)} encounterId={remindFor?.encounter_id ?? 0} patientName={remindFor?.patient_name ?? ''} task={remindFor} />
    </div>
  );
}
