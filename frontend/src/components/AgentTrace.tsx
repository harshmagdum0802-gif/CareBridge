import { useEffect, useRef, useState } from 'react';
import { Bot, Check, ChevronDown, ChevronRight, CircleX, ClipboardCheck, FileText, FlaskConical, LoaderCircle, Phone, Pill, Search, ShieldCheck, TriangleAlert, Workflow, Wrench } from 'lucide-react';
import type { AgentInfo, AgentKey, AgentRun, AgentRunSummary, AgentStep, CriticReport } from '../types/api';
import { api } from '../lib/api';
import { duration, humanize } from '../lib/format';
import { Badge, Callout, ModeBadge, cx } from './ui';
import { CitationChip, Markdown } from './Markdown';

const AGENT_ICON: Record<AgentKey, typeof Bot> = {
  orchestrator: Workflow,
  risk_analyst: FlaskConical,
  evidence_retriever: Search,
  intervention_planner: ClipboardCheck,
  medication_safety: Pill,
  discharge_writer: FileText,
  followup_coordinator: Phone,
  safety_critic: ShieldCheck,
};
export const agentIcon = (k: AgentKey) => AGENT_ICON[k] ?? Bot;

export interface AgentStreamState {
  summary: AgentRunSummary | null;
  steps: AgentStep[];
  run: AgentRun | null;
  phase: 'idle' | 'connecting' | 'streaming' | 'polling' | 'done' | 'failed';
  transport: 'sse' | 'poll' | null;
  error: string | null;
}
const EMPTY: AgentStreamState = { summary: null, steps: [], run: null, phase: 'idle', transport: null, error: null };

function upsert(steps: AgentStep[], s: AgentStep): AgentStep[] {
  const next = steps.filter((x) => x.index !== s.index);
  next.push(s);
  return next.sort((a, b) => a.index - b.index);
}

/** Follows one agent run over Server-Sent Events, falling back to polling if the stream drops. */
export function useAgentRunStream(runId: number | null, onFinished?: (run: AgentRun) => void): AgentStreamState {
  const [state, setState] = useState<AgentStreamState>(EMPTY);
  const finishedRef = useRef(onFinished);
  finishedRef.current = onFinished;

  useEffect(() => {
    if (runId === null) {
      setState(EMPTY);
      return;
    }
    let closed = false;
    let pollTimer: ReturnType<typeof setTimeout> | undefined;
    setState({ ...EMPTY, phase: 'connecting', transport: 'sse' });

    const finish = (run: AgentRun) => {
      closed = true;
      setState((s) => ({ ...s, run, summary: run, steps: run.steps.length ? [...run.steps].sort((a, b) => a.index - b.index) : s.steps, phase: run.status === 'failed' ? 'failed' : 'done', error: run.error }));
      finishedRef.current?.(run);
    };
    const poll = async () => {
      if (closed) return;
      try {
        const run = await api.agentRun(runId);
        if (closed) return;
        if (run.status === 'completed' || run.status === 'failed') return finish(run);
        setState((s) => ({ ...s, summary: run, steps: [...run.steps].sort((a, b) => a.index - b.index), phase: 'polling', transport: 'poll' }));
      } catch (e) {
        if (closed) return;
        setState((s) => ({ ...s, error: e instanceof Error ? e.message : 'Lost connection to the run' }));
      }
      pollTimer = setTimeout(() => void poll(), 900);
    };

    const es = new EventSource(api.agentStreamUrl(runId));
    const parse = <D,>(e: Event): D | null => {
      try {
        return JSON.parse((e as MessageEvent<string>).data) as D;
      } catch {
        return null;
      }
    };
    es.addEventListener('run_started', (e) => {
      const d = parse<AgentRunSummary>(e);
      if (d) setState((s) => ({ ...s, summary: d, phase: 'streaming' }));
    });
    const onStep = (e: Event) => {
      const d = parse<AgentStep>(e);
      if (d) setState((s) => ({ ...s, steps: upsert(s.steps, d), phase: 'streaming' }));
    };
    es.addEventListener('step_started', onStep);
    es.addEventListener('step_completed', onStep);
    es.addEventListener('step_failed', onStep);
    const onEnd = (e: Event) => {
      const d = parse<AgentRun>(e);
      es.close();
      if (d) finish(d);
      else void poll();
    };
    es.addEventListener('run_completed', onEnd);
    es.addEventListener('run_failed', onEnd);
    es.onerror = () => {
      if (closed) return;
      // The server closes the stream after the final event; anything else falls back to polling.
      es.close();
      void poll();
    };
    return () => {
      closed = true;
      es.close();
      if (pollTimer) clearTimeout(pollTimer);
    };
  }, [runId]);

  return state;
}

function StepIcon({ step }: { step: AgentStep }) {
  const Icon = agentIcon(step.agent);
  const running = step.status === 'running';
  const failed = step.status === 'failed';
  return (
    <span className={cx('relative z-[1] flex h-9 w-9 shrink-0 items-center justify-center rounded-full border-2 bg-surface', running && 'pulse-ring')}
      style={{ borderColor: failed ? 'var(--tier-critical)' : running ? 'var(--accent)' : 'var(--line-strong)', color: failed ? 'var(--tier-critical-ink)' : running ? 'var(--accent-text)' : 'var(--ink-2)' }}>
      <Icon size={16} aria-hidden />
    </span>
  );
}

function StepCard({ step, defaultOpen }: { step: AgentStep; defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const [showJson, setShowJson] = useState(false);
  useEffect(() => setOpen(defaultOpen), [defaultOpen]);
  const running = step.status === 'running';
  return (
    <li className="relative flex gap-3 pb-4 last:pb-0 anim-rise">
      <span className="absolute bottom-0 left-[17px] top-9 w-px bg-line" aria-hidden />
      <StepIcon step={step} />
      <div className="min-w-0 flex-1 rounded-xl border border-line bg-surface">
        <button type="button" className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 px-3.5 py-2.5 text-left" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
          {open ? <ChevronDown size={14} className="text-ink-3" aria-hidden /> : <ChevronRight size={14} className="text-ink-3" aria-hidden />}
          <span className="text-[13.5px] font-semibold text-ink">{step.agent_name}</span>
          <span className="hidden text-[12px] text-ink-3 sm:inline">{step.role}</span>
          <span className="ml-auto flex flex-wrap items-center gap-1.5">
            {running && <Badge tone="accent" icon={<LoaderCircle size={11} className="animate-spin" aria-hidden />}>Working</Badge>}
            {step.status === 'completed' && <Badge tone="good" icon={<Check size={11} aria-hidden />}>Done</Badge>}
            {step.status === 'failed' && <Badge tone="critical" icon={<CircleX size={11} aria-hidden />}>Failed</Badge>}
            {step.status === 'skipped' && <Badge>Skipped</Badge>}
            <ModeBadge mode={step.mode} model={step.model} compact />
            {step.duration_ms !== null && <span className="chip num">{duration(step.duration_ms)}</span>}
            {step.tokens && <span className="chip num" title="Input / output tokens">{step.tokens.input_tokens} / {step.tokens.output_tokens} tok</span>}
          </span>
        </button>
        {open && (
          <div className="space-y-2.5 border-t border-line px-3.5 py-3 text-[13px]">
            <div><span className="eyebrow mr-2">Input</span><span className="text-ink-2">{step.input_summary}</span></div>
            {step.tools_used.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="eyebrow mr-1">Tools</span>
                {step.tools_used.map((t, i) => (
                  <span key={i} className="chip" title={`${t.args_summary} -> ${t.result_summary}`}><Wrench size={10} aria-hidden /> {t.name}<span className="font-normal text-ink-3">: {t.result_summary}</span></span>
                ))}
              </div>
            )}
            {running ? (
              <div className="flex items-center gap-2 text-ink-3"><LoaderCircle size={14} className="animate-spin" aria-hidden /> {step.agent_name} is working...</div>
            ) : (
              <div><div className="eyebrow mb-1">Output</div><Markdown text={step.output_summary || 'No output.'} citations={step.citations} /></div>
            )}
            {step.error && <Callout tone="warn" title={step.mode === 'offline' && step.status !== 'failed' ? 'Live call failed, the offline engine produced this step' : 'Step error'}>{step.error}</Callout>}
            {step.citations.length > 0 && (
              <div className="flex flex-wrap items-center gap-1">
                <span className="eyebrow mr-1">Evidence</span>
                {step.citations.map((c) => <CitationChip key={`${c.id}-${c.chunk_id}`} cite={c} label={`${c.id} ${c.doc_title}`} />)}
              </div>
            )}
            {step.output && (
              <div>
                <button type="button" className="text-[12px] font-semibold text-accent-text hover:underline" onClick={() => setShowJson((v) => !v)} aria-expanded={showJson}>
                  {showJson ? 'Hide' : 'Show'} structured output
                </button>
                {showJson && <pre className="mt-1.5 max-h-64 overflow-auto rounded-lg bg-surface-2 p-3 text-[11.5px] leading-relaxed text-ink-2">{JSON.stringify(step.output, null, 2)}</pre>}
              </div>
            )}
          </div>
        )}
      </div>
    </li>
  );
}

export function CriticPanel({ critic }: { critic: CriticReport }) {
  const tone = critic.verdict === 'pass' ? 'good' : critic.verdict === 'pass_with_warnings' ? 'warn' : 'critical';
  return (
    <div className="space-y-2.5">
      <Callout tone={tone} title={<>Safety critic: {humanize(critic.verdict)}{critic.revised ? ' (plan was revised once)' : ''}</>}>{critic.summary}</Callout>
      {critic.findings.length > 0 && (
        <ul className="m-0 list-none space-y-1.5 p-0">
          {critic.findings.map((f, i) => (
            <li key={i} className="rounded-lg border border-line px-3 py-2 text-[12.5px]">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone={f.severity === 'blocker' ? 'critical' : f.severity === 'warning' ? 'warn' : 'neutral'} icon={f.severity === 'info' ? undefined : <TriangleAlert size={10} aria-hidden />}>{humanize(f.severity)}</Badge>
                <span className="chip">{humanize(f.category)}</span>
              </div>
              <div className="mt-1 text-ink">{f.message}</div>
              {f.recommendation && <div className="text-ink-2">Recommendation: {f.recommendation}</div>}
            </li>
          ))}
        </ul>
      )}
      {critic.checks_run.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {critic.checks_run.map((c) => <span key={c} className="chip"><Check size={10} aria-hidden /> {humanize(c)}</span>)}
        </div>
      )}
    </div>
  );
}

/** Pipeline strip + step-by-step timeline of one run. */
export function AgentTrace({ state, roster }: { state: AgentStreamState; roster: AgentInfo[] }) {
  const { steps, summary, phase } = state;
  const live = phase === 'streaming' || phase === 'polling' || phase === 'connecting';
  const latest = new Map<AgentKey, AgentStep>();
  steps.forEach((s) => latest.set(s.agent, s));
  const lastIndex = steps.length ? steps[steps.length - 1].index : -1;
  return (
    <div className="space-y-4">
      {roster.length > 0 && (
        <ol className="m-0 flex list-none flex-wrap gap-1.5 p-0" aria-label="Agent pipeline progress">
          {roster.map((a) => {
            const st = latest.get(a.key);
            const Icon = agentIcon(a.key);
            const status = st?.status;
            return (
              <li key={a.key} className={cx('flex items-center gap-1.5 rounded-lg border px-2 py-1.5 text-[12px] font-semibold transition-colors', status === 'running' ? 'border-accent text-ink' : 'border-line text-ink-2')}
                style={{ background: status === 'completed' ? 'var(--tier-low-bg)' : status === 'failed' ? 'var(--tier-critical-bg)' : status === 'running' ? 'var(--accent-soft)' : 'var(--surface)' }} title={a.description}>
                {status === 'running' ? <LoaderCircle size={13} className="animate-spin" aria-label="running" /> : status === 'completed' ? <Check size={13} aria-label="completed" /> : status === 'failed' ? <CircleX size={13} aria-label="failed" /> : <Icon size={13} aria-hidden />}
                {a.name}
              </li>
            );
          })}
        </ol>
      )}
      {summary && (
        <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-ink-3" aria-live="polite">
          <span className="chip num">Run #{summary.id}</span>
          <ModeBadge mode={summary.mode} model={summary.model} />
          {summary.force_offline && <span className="chip">Forced offline</span>}
          <span className="chip">{state.transport === 'poll' ? 'Polling' : 'Live stream (SSE)'}</span>
          {live ? <span className="inline-flex items-center gap-1"><LoaderCircle size={12} className="animate-spin" aria-hidden /> {steps.filter((s) => s.status !== 'running').length} of {summary.steps_total} steps</span>
            : <span className="num">{steps.length} steps{state.run?.duration_ms ? ` in ${duration(state.run.duration_ms)}` : ''}</span>}
          {state.run && state.run.usage.llm_calls > 0 && <span className="chip num">{state.run.usage.llm_calls} LLM calls, {state.run.usage.input_tokens + state.run.usage.output_tokens} tokens</span>}
        </div>
      )}
      {phase === 'connecting' && !steps.length && <div className="flex items-center gap-2 text-[13px] text-ink-3"><LoaderCircle size={14} className="animate-spin" aria-hidden /> Connecting to the care team...</div>}
      <ol className="m-0 list-none p-0">
        {steps.map((s) => <StepCard key={s.index} step={s} defaultOpen={live ? s.index >= lastIndex - 1 : s.agent !== 'orchestrator' || s.index === lastIndex} />)}
      </ol>
      {phase === 'failed' && <Callout tone="critical" title="The run failed">{state.error ?? 'Unknown error'}</Callout>}
    </div>
  );
}
