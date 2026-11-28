import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { Bot, ChevronRight, Wrench } from 'lucide-react';
import { api } from '../lib/api';
import { LANGUAGE_NAMES, duration, humanize, relTime } from '../lib/format';
import { Badge, Card, EmptyState, ErrorState, ModeBadge, PageHeader, Pagination, QueryView, Skeleton, SkeletonRows, cx } from '../components/ui';
import { AgentTrace, agentIcon, useAgentRunStream } from '../components/AgentTrace';

export default function Agents() {
  const roster = useQuery({ queryKey: ['agents'], queryFn: api.agents, staleTime: Infinity });
  const [page, setPage] = useState(1);
  const runs = useQuery({ queryKey: ['agent-runs', 'all', page], queryFn: () => api.agentRuns({ page, page_size: 12 }), placeholderData: keepPreviousData, refetchInterval: 20_000 });
  const [runId, setRunId] = useState<number | null>(null);
  useEffect(() => { if (runId === null && runs.data?.items.length) setRunId(runs.data.items[0].id); }, [runs.data, runId]);
  const state = useAgentRunStream(runId);

  return (
    <div>
      <PageHeader eyebrow="Multi-agent orchestration" title="AI care team" description="Eight agents, each with its own role prompt and tools. The orchestrator plans the work and assembles the result; the safety critic checks the whole draft before any clinician sees it." />
      <Card title="The pipeline" subtitle="Agents run in this order. Each step is recorded with its inputs, tools, evidence, duration and the mode it actually ran in.">
        <QueryView query={roster} skeleton={<Skeleton style={{ height: 150 }} />}>
          {(agents) => (
            <ol className="m-0 grid list-none gap-2.5 p-0 sm:grid-cols-2 xl:grid-cols-4">
              {agents.map((a, i) => { const Icon = agentIcon(a.key); return (
                <li key={a.key} className="relative rounded-xl border border-line bg-surface p-3">
                  <div className="flex items-center gap-2"><span className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent-soft text-accent-text"><Icon size={15} aria-hidden /></span>
                    <div className="min-w-0"><div className="text-[13.5px] font-semibold leading-tight">{a.name}</div><div className="text-[11px] text-ink-3 num">Step {a.order + 1} of {agents.length}</div></div>
                    {i < agents.length - 1 && <ChevronRight size={14} className="ml-auto text-ink-3" aria-hidden />}</div>
                  <p className="mb-2 mt-2 text-[12.5px] leading-snug text-ink-2">{a.description || a.role}</p>
                  <div className="flex flex-wrap gap-1">{a.tools.map((t) => <span key={t} className="chip"><Wrench size={9} aria-hidden />{t}</span>)}</div>
                </li>); })}
            </ol>
          )}
        </QueryView>
      </Card>

      <div className="mt-4 grid items-start gap-4 xl:grid-cols-[360px_minmax(0,1fr)]">
        <Card title="Run history" subtitle="All patients, newest first" flush>
          {runs.isError && !runs.data ? <ErrorState error={runs.error} onRetry={() => void runs.refetch()} compact /> : !runs.data ? <div className="p-3"><SkeletonRows rows={6} height={56} /></div> : runs.data.items.length === 0 ? (
            <EmptyState icon={<Bot size={22} aria-hidden />} title="No runs yet" body="Open a patient and choose Run AI care team." />
          ) : (
            <>
              <ul className="m-0 list-none space-y-1 p-2">
                {runs.data.items.map((r) => (
                  <li key={r.id}><button type="button" onClick={() => setRunId(r.id)} aria-current={r.id === runId} className={cx('w-full rounded-[10px] px-2.5 py-2 text-left', r.id === runId ? 'bg-accent-soft' : 'hover:bg-surface-2')}>
                    <div className="flex items-center justify-between gap-2"><span className="truncate text-[13.5px] font-semibold">{r.patient_name}</span><span className="text-[11.5px] text-ink-3 num">#{r.id} · {relTime(r.started_at)}</span></div>
                    <div className="mt-1 flex flex-wrap items-center gap-1">
                      <Badge tone={r.status === 'completed' ? 'good' : r.status === 'failed' ? 'critical' : 'accent'}>{humanize(r.status)}</Badge><ModeBadge mode={r.mode} compact />
                      {r.critic_verdict && <Badge tone={r.critic_verdict === 'pass' ? 'good' : r.critic_verdict === 'pass_with_warnings' ? 'warn' : 'critical'}>Critic: {humanize(r.critic_verdict)}</Badge>}
                      <span className="chip">{LANGUAGE_NAMES[r.language]}</span>{r.duration_ms !== null && <span className="chip num">{duration(r.duration_ms)}</span>}
                    </div></button></li>
                ))}
              </ul>
              <div className="px-3 pb-3"><Pagination page={runs.data.page} pages={runs.data.pages} total={runs.data.total} onPage={setPage} /></div>
            </>
          )}
        </Card>
        <Card title={state.summary ? `Trace: ${state.summary.patient_name}` : 'Run trace'} subtitle={state.summary ? `${state.summary.mrn} · started ${relTime(state.summary.started_at)}${state.summary.started_by ? ` by ${state.summary.started_by.name}` : ' during seeding'}` : 'Select a run to replay its steps'}
          actions={state.summary ? <Link to={`/encounters/${state.summary.encounter_id}?tab=agents`} className="btn btn-secondary btn-sm">Open patient</Link> : undefined}>
          {runId === null ? <EmptyState icon={<Bot size={22} aria-hidden />} title="No run selected" /> : <AgentTrace state={state} roster={roster.data ?? []} />}
        </Card>
      </div>
    </div>
  );
}
