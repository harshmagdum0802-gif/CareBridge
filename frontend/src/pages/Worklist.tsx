import { useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowDown, ArrowUp, ClipboardCheck, Clock, Download, ListChecks, Search, UserCheck, X } from 'lucide-react';
import type { RiskTier, WorklistItem } from '../types/api';
import { api } from '../lib/api';
import type { Query } from '../lib/api';
import { TIERS, TIER_LABEL, fmtDay, relTime } from '../lib/format';
import { useSession } from '../lib/session';
import { Avatar, Badge, Button, Card, EmptyState, ErrorState, PageHeader, Pagination, Select, SkeletonRows, cx, useDebounced, useToast } from '../components/ui';
import { DriverChips, PlanStatusBadge, PriorityBadge, TierBadge, tierColor } from '../components/risk';

type SortKey = 'priority' | 'risk' | 'name' | 'discharge_date' | 'next_task_due';

function stageText(i: WorklistItem): string {
  if (i.stage === 'pre_discharge') {
    if (i.days_to_discharge === null) return 'Inpatient';
    if (i.days_to_discharge <= 0) return 'Discharge due today';
    return `Discharge in ${i.days_to_discharge} d`;
  }
  return `Day ${i.days_since_discharge ?? 0} of 30 after discharge`;
}

export default function Worklist() {
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const { reference, user, persona } = useSession();

  const [tiers, setTiers] = useState<RiskTier[]>(() => (sp.get('tier')?.split(',').filter((t): t is RiskTier => (TIERS as string[]).includes(t)) ?? []));
  const [department, setDepartment] = useState('');
  const [stage, setStage] = useState('');
  const [coordinator, setCoordinator] = useState(sp.get('coordinator_id') ?? '');
  const [review, setReview] = useState('');
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState<SortKey>('priority');
  const [order, setOrder] = useState<'asc' | 'desc'>('desc');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkTo, setBulkTo] = useState('');
  const q = useDebounced(search.trim());

  const filters: Query = { tier: tiers, department, stage, coordinator_id: coordinator, review, overdue_only: overdueOnly ? 'true' : undefined, q };
  const query = useQuery({
    queryKey: ['worklist', filters, sort, order, page],
    queryFn: () => api.worklist({ ...filters, sort, order, page, page_size: 20 }),
    placeholderData: keepPreviousData,
  });
  const coordinators = useMemo(() => (reference?.users ?? []).filter((u) => u.role === 'coordinator'), [reference]);

  const assign = useMutation({
    mutationFn: (v: { ids: number[]; to: number | null }) => api.assign({ encounter_ids: v.ids, coordinator_id: v.to }),
    onSuccess: (r) => {
      toast.success(r.coordinator ? `Assigned ${r.updated} patient${r.updated === 1 ? '' : 's'} to ${r.coordinator.name}` : `Unassigned ${r.updated} patient${r.updated === 1 ? '' : 's'}`);
      setSelected(new Set());
      void qc.invalidateQueries({ queryKey: ['worklist'] });
      void qc.invalidateQueries({ queryKey: ['workload'] });
    },
    onError: (e) => toast.error('Assignment failed', e),
  });
  const exportCsv = useMutation({ mutationFn: () => api.exportWorklist({ ...filters, sort, order }), onSuccess: () => toast.success('Worklist exported', 'worklist.csv was downloaded.'), onError: (e) => toast.error('Export failed', e) });

  const reset = (fn: () => void) => { fn(); setPage(1); };
  const toggleSort = (k: SortKey) => {
    if (sort === k) setOrder((o) => (o === 'asc' ? 'desc' : 'asc'));
    else { setSort(k); setOrder(k === 'name' || k === 'next_task_due' ? 'asc' : 'desc'); }
    setPage(1);
  };
  const Th = ({ k, children, className }: { k: SortKey; children: string; className?: string }) => (
    <th className={className} aria-sort={sort === k ? (order === 'asc' ? 'ascending' : 'descending') : 'none'}>
      <button type="button" className="inline-flex items-center gap-1 uppercase tracking-[0.06em] hover:text-ink" onClick={() => toggleSort(k)}>
        {children}{sort === k && (order === 'asc' ? <ArrowUp size={11} aria-hidden /> : <ArrowDown size={11} aria-hidden />)}
      </button>
    </th>
  );
  const data = query.data;
  const s = data?.summary;
  const items = data?.items ?? [];
  const allSelected = items.length > 0 && items.every((i) => selected.has(i.encounter_id));
  const hasFilters = tiers.length > 0 || department || stage || coordinator || review || overdueOnly || search;

  return (
    <div>
      <PageHeader eyebrow="Care coordination" title="Prioritised worklist"
        description="Active patients ranked by risk percentile, discharge urgency, review status and overdue follow-ups. Suggested interventions are drafts until a clinician signs off."
        actions={<Button icon={<Download size={14} aria-hidden />} loading={exportCsv.isPending} onClick={() => exportCsv.mutate()}>Export CSV</Button>} />

      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
        {TIERS.map((t) => {
          const on = tiers.includes(t);
          return (
            <button key={t} type="button" aria-pressed={on} onClick={() => reset(() => setTiers((x) => (on ? x.filter((y) => y !== t) : [...x, t])))}
              className={cx('card px-3.5 py-2.5 text-left transition-transform hover:-translate-y-0.5', on && 'ring-2 ring-accent')}>
              <div className="flex items-center gap-1.5 text-[12px] font-semibold text-ink-2"><span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: tierColor(t) }} aria-hidden />{TIER_LABEL[t]}</div>
              <div className="display num text-[24px] font-semibold leading-tight">{s ? s.by_tier[t] ?? 0 : '-'}</div>
            </button>
          );
        })}
        {([['Awaiting review', s?.pending_review, <ClipboardCheck size={13} aria-hidden />, () => setReview(review === 'pending' ? '' : 'pending'), review === 'pending'],
          ['Unassigned', s?.unassigned, <UserCheck size={13} aria-hidden />, () => setCoordinator(coordinator === 'none' ? '' : 'none'), coordinator === 'none'],
          ['Overdue tasks', s?.overdue_tasks, <Clock size={13} aria-hidden />, () => setOverdueOnly((v) => !v), overdueOnly]] as const).map(([label, value, icon, fn, on]) => (
          <button key={label} type="button" aria-pressed={on} onClick={() => reset(fn)} className={cx('card px-3.5 py-2.5 text-left transition-transform hover:-translate-y-0.5', on && 'ring-2 ring-accent')}>
            <div className="flex items-center gap-1.5 text-[12px] font-semibold text-ink-2">{icon}{label}</div>
            <div className="display num text-[24px] font-semibold leading-tight">{value ?? '-'}</div>
          </button>
        ))}
      </div>

      <Card flush>
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
          <div className="relative min-w-[220px] flex-1">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
            <input className="input pl-8" placeholder="Search name, MRN or diagnosis" aria-label="Search the worklist" value={search} onChange={(e) => reset(() => setSearch(e.target.value))} />
          </div>
          <Select label="Department" className="w-[180px]" value={department} onChange={(v) => reset(() => setDepartment(v))} placeholder="All departments" options={(reference?.departments ?? []).map((d) => ({ value: d.name, label: d.name }))} />
          <Select label="Stage" className="w-[150px]" value={stage} onChange={(v) => reset(() => setStage(v))} placeholder="Any stage" options={[{ value: 'pre_discharge', label: 'Before discharge' }, { value: 'post_discharge', label: 'After discharge' }]} />
          <Select label="Coordinator" className="w-[180px]" value={coordinator} onChange={(v) => reset(() => setCoordinator(v))} placeholder="Any coordinator"
            options={[...(persona === 'coordinator' && user ? [{ value: 'me', label: 'My patients' }] : []), { value: 'none', label: 'Unassigned' }, ...coordinators.map((c) => ({ value: String(c.id), label: c.name }))]} />
          <Select label="Review status" className="w-[150px]" value={review} onChange={(v) => reset(() => setReview(v))} placeholder="Any review state" options={[{ value: 'pending', label: 'Awaiting review' }, { value: 'reviewed', label: 'Reviewed' }]} />
          {hasFilters && <Button variant="ghost" size="sm" icon={<X size={13} aria-hidden />} onClick={() => { setTiers([]); setDepartment(''); setStage(''); setCoordinator(''); setReview(''); setOverdueOnly(false); setSearch(''); setPage(1); }}>Clear</Button>}
        </div>

        {selected.size > 0 && (
          <div className="flex flex-wrap items-center gap-2 border-b border-line bg-accent-soft px-4 py-2.5 text-[13px] anim-fade" role="region" aria-label="Bulk actions">
            <span className="font-semibold text-accent-text num">{selected.size} selected</span>
            <Select label="Assign selected to" className="w-[200px]" value={bulkTo} onChange={setBulkTo} placeholder="Choose coordinator" options={[...coordinators.map((c) => ({ value: String(c.id), label: c.name })), { value: 'none', label: 'Unassign' }]} />
            <Button variant="primary" size="sm" disabled={!bulkTo} loading={assign.isPending} onClick={() => assign.mutate({ ids: [...selected], to: bulkTo === 'none' ? null : Number(bulkTo) })}>Apply</Button>
            <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>Cancel</Button>
          </div>
        )}

        {query.isError && !data ? <ErrorState error={query.error} onRetry={() => void query.refetch()} /> : !data ? <div className="p-4"><SkeletonRows rows={8} height={64} /></div> : items.length === 0 ? (
          <EmptyState icon={<ListChecks size={22} aria-hidden />} title="No patients match these filters" body="Clear a filter to widen the list. The worklist holds inpatients and discharged patients inside their 30-day window." />
        ) : (
          <div className={cx('overflow-x-auto transition-opacity', query.isFetching && 'opacity-60')}>
            <table className="table">
              <thead><tr>
                <th className="w-8"><input type="checkbox" aria-label="Select all on this page" checked={allSelected} onChange={() => setSelected(allSelected ? new Set() : new Set(items.map((i) => i.encounter_id)))} /></th>
                <Th k="priority">Priority</Th><Th k="name">Patient</Th><Th k="risk">Risk</Th><th>Top risk drivers</th><th>Suggested interventions</th><Th k="next_task_due">Follow-up</Th><th>Coordinator</th><th><span className="sr-only">Actions</span></th>
              </tr></thead>
              <tbody>
                {items.map((i) => (
                  <tr key={i.encounter_id} className="row-hover">
                    <td><input type="checkbox" aria-label={`Select ${i.name}`} checked={selected.has(i.encounter_id)} onChange={() => setSelected((x) => { const n = new Set(x); if (n.has(i.encounter_id)) n.delete(i.encounter_id); else n.add(i.encounter_id); return n; })} /></td>
                    <td className="min-w-[200px]">
                      <div className="flex items-center gap-2" title={i.priority_reasons.join('\n')}>
                        <span className="display num text-[22px] font-semibold leading-none">{i.priority_score}</span>
                        <div className="h-1.5 w-12 overflow-hidden rounded-full bg-surface-3" aria-hidden><div className="h-full rounded-full bg-ink" style={{ width: `${i.priority_score}%` }} /></div>
                      </div>
                      <ul className="m-0 mt-1 list-none space-y-0.5 p-0 text-[11.5px] leading-snug text-ink-3">{i.priority_reasons.slice(0, 3).map((r) => <li key={r}>{r}</li>)}</ul>
                    </td>
                    <td className="min-w-[190px]">
                      <Link to={`/encounters/${i.encounter_id}`} className="font-semibold text-ink hover:underline">{i.name}</Link>
                      <div className="text-[12px] text-ink-2">{i.age} {i.gender} · {i.mrn}</div>
                      <div className="text-[12px] text-ink-2">{i.department} · {i.primary_diagnosis}</div>
                      <div className="mt-1"><Badge tone={i.stage === 'pre_discharge' ? 'info' : 'neutral'}>{stageText(i)}</Badge></div>
                    </td>
                    <td className="whitespace-nowrap">
                      <TierBadge tier={i.risk.effective_tier} score={i.risk.risk_score} overridden={i.risk.effective_tier !== i.risk.tier} />
                      <div className="mt-1 text-[11.5px] text-ink-3 num">{i.risk.percentile.toFixed(0)}th percentile</div>
                      {i.pending_reviews > 0 && <div className="mt-1"><Badge tone="warn" icon={<Clock size={10} aria-hidden />}>{i.pending_reviews} to review</Badge></div>}
                    </td>
                    <td className="min-w-[180px]"><DriverChips drivers={i.top_drivers} /></td>
                    <td className="min-w-[230px]">
                      {i.suggested_interventions.length === 0 ? <span className="text-[12px] text-ink-3">No plan drafted</span> : (
                        <ul className="m-0 list-none space-y-1 p-0">
                          {i.suggested_interventions.slice(0, 3).map((iv) => <li key={iv.id} className="flex items-center gap-1.5 text-[12.5px]"><PriorityBadge priority={iv.priority} /><span className="truncate" title={iv.title}>{iv.title}</span></li>)}
                          {i.suggested_interventions.length > 3 && <li className="text-[11.5px] text-ink-3">+{i.suggested_interventions.length - 3} more</li>}
                        </ul>
                      )}
                      <div className="mt-1.5"><PlanStatusBadge status={i.plan_status} /></div>
                    </td>
                    <td className="whitespace-nowrap text-[12.5px]">
                      <div className="num">{i.open_tasks} open{i.overdue_tasks > 0 && <> · <b style={{ color: 'var(--tier-critical-ink)' }}>{i.overdue_tasks} overdue</b></>}</div>
                      <div className="text-[11.5px] text-ink-3">{i.next_task_due ? `Next ${relTime(i.next_task_due)}` : i.discharge_date ? `Discharged ${fmtDay(i.discharge_date)}` : `Expected ${fmtDay(i.expected_discharge_date)}`}</div>
                    </td>
                    <td>
                      <div className="flex items-center gap-1.5">
                        <Avatar user={i.coordinator} size={24} />
                        <select className="input !w-[132px] !py-1 text-[12px]" aria-label={`Coordinator for ${i.name}`} value={i.coordinator ? String(i.coordinator.id) : ''} disabled={assign.isPending}
                          onChange={(e) => assign.mutate({ ids: [i.encounter_id], to: e.target.value ? Number(e.target.value) : null })}>
                          <option value="">Unassigned</option>
                          {coordinators.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                        </select>
                      </div>
                    </td>
                    <td className="whitespace-nowrap text-right">
                      {i.pending_reviews > 0 && <Button size="sm" variant="ghost" onClick={() => nav(`/review?encounter=${i.encounter_id}`)} title="Open in the clinician review queue" icon={<ClipboardCheck size={13} aria-hidden />}>Review</Button>}
                      <Button size="sm" onClick={() => nav(`/encounters/${i.encounter_id}`)}>Open</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && <div className="px-4 pb-3"><Pagination page={data.page} pages={data.pages} total={data.total} onPage={setPage} /></div>}
      </Card>
    </div>
  );
}
