import { Fragment, useState } from 'react';
import { Link } from 'react-router-dom';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { ChevronDown, ChevronRight, ScrollText, Search } from 'lucide-react';
import { api } from '../lib/api';
import { fmtDateTime, humanize } from '../lib/format';
import { useSession } from '../lib/session';
import { Badge, Card, EmptyState, ErrorState, PageHeader, Pagination, Select, SkeletonRows, cx, useDebounced } from '../components/ui';
import type { Tone } from '../components/ui';

const GROUPS = ['patient', 'encounter', 'risk', 'plan', 'intervention', 'task', 'reminder', 'summary', 'agent_run'];
function toneFor(action: string): Tone {
  if (action.endsWith('.reviewed')) return 'good';
  if (action.endsWith('.failed')) return 'critical';
  if (action.endsWith('.sent')) return 'info';
  if (action.startsWith('agent_run') || action.endsWith('.generated') || action.endsWith('.scored')) return 'accent';
  return 'neutral';
}

export default function Audit() {
  const { reference } = useSession();
  const [action, setAction] = useState('');
  const [actor, setActor] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<number | null>(null);
  const q = useDebounced(search.trim());
  const actions = useQuery({ queryKey: ['audit-actions'], queryFn: api.auditActions, staleTime: 120_000 });
  const params = { action, actor_id: actor, q, from: from ? new Date(`${from}T00:00:00`).toISOString() : undefined, to: to ? new Date(`${to}T23:59:59`).toISOString() : undefined, page, page_size: 30 };
  const list = useQuery({ queryKey: ['audit', params], queryFn: () => api.audit(params), placeholderData: keepPreviousData });
  const reset = (fn: () => void) => { fn(); setPage(1); };

  return (
    <div>
      <PageHeader eyebrow="Governance" title="Audit log" description="An append-only record of every score, AI draft, clinician decision, task update and message. System actions are recorded as System; everything else carries the acting staff member." />
      <Card flush>
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
          <div className="relative min-w-[220px] flex-1"><Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
            <input className="input pl-8" placeholder="Search summaries and patient names" aria-label="Search the audit log" value={search} onChange={(e) => reset(() => setSearch(e.target.value))} /></div>
          <Select label="Action" className="w-[210px]" value={action} onChange={(v) => reset(() => setAction(v))} placeholder="Any action"
            options={[...GROUPS.map((g) => ({ value: `${g}.*`, label: `All ${humanize(g).toLowerCase()} events` })), ...(actions.data ?? []).map((a) => ({ value: a, label: a }))]} />
          <Select label="Actor" className="w-[190px]" value={actor} onChange={(v) => reset(() => setActor(v))} placeholder="Anyone" options={(reference?.users ?? []).map((u) => ({ value: String(u.id), label: u.name }))} />
          <label className="flex items-center gap-1.5 text-[12px] text-ink-3">From<input type="date" className="input !w-auto" value={from} onChange={(e) => reset(() => setFrom(e.target.value))} /></label>
          <label className="flex items-center gap-1.5 text-[12px] text-ink-3">To<input type="date" className="input !w-auto" value={to} onChange={(e) => reset(() => setTo(e.target.value))} /></label>
        </div>
        {list.isError && !list.data ? <ErrorState error={list.error} onRetry={() => void list.refetch()} /> : !list.data ? <div className="p-4"><SkeletonRows rows={10} /></div> : list.data.items.length === 0 ? (
          <EmptyState icon={<ScrollText size={22} aria-hidden />} title="No audit entries match" body="Widen the date range or clear a filter." />
        ) : (
          <div className={cx('overflow-x-auto', list.isFetching && 'opacity-60')}>
            <table className="table">
              <thead><tr><th className="w-8"><span className="sr-only">Details</span></th><th>When</th><th>Actor</th><th>Action</th><th>What happened</th><th>Patient</th></tr></thead>
              <tbody>
                {list.data.items.map((e) => (
                  <Fragment key={e.id}>
                    <tr className="row-hover">
                      <td>{e.details && <button type="button" className="text-ink-3 hover:text-ink" aria-expanded={open === e.id} aria-label="Show details" onClick={() => setOpen(open === e.id ? null : e.id)}>{open === e.id ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}</button>}</td>
                      <td className="num whitespace-nowrap text-ink-2">{fmtDateTime(e.at)}</td>
                      <td className="whitespace-nowrap"><span className="font-semibold">{e.actor_name}</span><div className="text-[11.5px] text-ink-3">{humanize(e.actor_role)}</div></td>
                      <td><Badge tone={toneFor(e.action)}>{e.action}</Badge></td>
                      <td className="max-w-[520px]">{e.summary}</td>
                      <td className="whitespace-nowrap">{e.encounter_id ? <Link to={`/encounters/${e.encounter_id}?tab=timeline`} className="font-semibold hover:underline">{e.patient_name ?? `Encounter ${e.encounter_id}`}</Link> : <span className="text-ink-3">n/a</span>}</td>
                    </tr>
                    {open === e.id && e.details && (
                      <tr><td /><td colSpan={5} className="!pt-0"><pre className="m-0 max-h-72 overflow-auto rounded-lg bg-surface-2 p-3 text-[11.5px] leading-relaxed text-ink-2">{JSON.stringify(e.details, null, 2)}</pre>
                        <div className="mt-1 text-[11.5px] text-ink-3 num">Entry #{e.id} · {e.entity_type}{e.entity_id !== null ? ` #${e.entity_id}` : ''}</div></td></tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {list.data && <div className="px-4 pb-3"><Pagination page={list.data.page} pages={list.data.pages} total={list.data.total} onPage={setPage} /></div>}
      </Card>
    </div>
  );
}
