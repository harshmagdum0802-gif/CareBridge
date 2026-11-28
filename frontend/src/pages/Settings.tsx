import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, Cpu, Database, FlaskConical, KeyRound, RefreshCw, Sparkles, TriangleAlert, Users } from 'lucide-react';
import { api } from '../lib/api';
import { fmtDateTime, num, pct, relTime } from '../lib/format';
import { PERSONA_LABEL, ROLE_LABEL, personaOf, useSession } from '../lib/session';
import { Avatar, Badge, Button, Callout, Card, ErrorState, PageHeader, Segmented, Skeleton } from '../components/ui';
import { TierBadge } from '../components/risk';

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="flex justify-between gap-4 border-b border-line py-1.5 text-[13px] last:border-0"><dt className="shrink-0 text-ink-3">{label}</dt><dd className="m-0 text-right font-medium">{children}</dd></div>;
}

export default function SettingsPage() {
  const qc = useQueryClient();
  const { users, user, switchUser, theme, toggleTheme, reference } = useSession();
  const q = useQuery({ queryKey: ['system-status'], queryFn: api.systemStatus });
  const health = useQuery({ queryKey: ['health'], queryFn: api.health, refetchInterval: 30_000, retry: false });
  if (q.isError && !q.data) return <div><PageHeader eyebrow="System" title="System status" /><Card><ErrorState error={q.error} onRetry={() => void q.refetch()} /></Card></div>;
  if (!q.data) return <div className="space-y-4"><Skeleton style={{ height: 80 }} /><Skeleton style={{ height: 300 }} /></div>;
  const s = q.data;
  const live = s.llm.mode === 'live';

  return (
    <div>
      <PageHeader eyebrow="System" title="System status" description={`${s.app_name}, version ${s.app_version}. ${s.hospital_name}.`}
        actions={<><Badge tone={health.data ? 'good' : health.isError ? 'critical' : 'neutral'}>{health.data ? 'API healthy' : health.isError ? 'API unreachable' : 'Checking API'}</Badge>
          <Button icon={<RefreshCw size={14} aria-hidden />} loading={q.isFetching} onClick={() => void qc.invalidateQueries({ queryKey: ['system-status'] })}>Refresh</Button></>} />

      <section className="card mb-4 overflow-hidden" aria-label="AI mode">
        <div className="flex flex-wrap items-center gap-4 px-5 py-5" style={{ background: live ? 'var(--accent-soft)' : 'var(--surface-2)' }}>
          <span className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl" style={{ background: live ? 'var(--accent)' : 'var(--surface-3)', color: live ? 'var(--accent-ink)' : 'var(--ink-2)' }}>{live ? <Sparkles size={26} aria-hidden /> : <Cpu size={26} aria-hidden />}</span>
          <div className="min-w-0 flex-1">
            <div className="eyebrow">AI generation mode</div>
            <h2 className="text-[26px] font-semibold leading-tight">{live ? `Live LLM: ${s.llm.model ?? 'model not reported'}` : 'Offline engine'}</h2>
            <p className="m-0 mt-0.5 text-[13.5px] text-ink-2">{s.llm.reason}</p>
          </div>
        </div>
        <div className="grid gap-x-8 px-5 py-4 md:grid-cols-2">
          <dl className="m-0">
            <Row label="Provider">{s.llm.provider}</Row>
            <Row label="API key"><span className="inline-flex items-center gap-1.5"><KeyRound size={12} aria-hidden />{s.llm.key_present ? 'Present (ANTHROPIC_API_KEY)' : 'Not configured'}</span></Row>
            <Row label="Configured model">{s.llm.model ?? 'None while offline'}</Row>
            <Row label="Last checked">{relTime(s.llm.last_checked_at)}</Row>
          </dl>
          <div className="space-y-2 pt-2 text-[13px] text-ink-2">
            <p className="m-0"><b className="text-ink">Offline engine:</b> {s.llm.offline_engine}.</p>
            <p className="m-0">Every plan, summary, reminder, chat answer and agent step carries the mode it was actually produced in. Offline output is never labelled as LLM output.</p>
            {!live && <p className="m-0">To go live, set <code>ANTHROPIC_API_KEY</code> in <code>backend/.env</code> and restart the server. If a live call fails, that step falls back to the offline engine and says so.</p>}
            {s.llm.last_error && <Callout tone="warn" title={<span className="inline-flex items-center gap-1.5"><TriangleAlert size={12} aria-hidden /> Last live-call error</span>}>{s.llm.last_error}</Callout>}
          </div>
        </div>
      </section>

      <div className="grid gap-4 xl:grid-cols-3">
        <Card title={<span className="inline-flex items-center gap-2"><FlaskConical size={16} aria-hidden /> Risk model</span>} actions={<Link to="/model" className="btn btn-secondary btn-sm">Model card</Link>}>
          {!s.model.available ? <Callout tone="critical" title="Model not available">Scoring endpoints return 503 until the model is trained with scripts/train_model.py.</Callout> : (
            <dl className="m-0">
              <Row label="Version"><span className="num">{s.model.model_version}</span></Row><Row label="Algorithm">{s.model.algorithm}</Row><Row label="Trained">{fmtDateTime(s.model.trained_at)}</Row>
              <Row label="ROC AUC (test)"><span className="num">{s.model.roc_auc?.toFixed(3) ?? 'n/a'}</span></Row><Row label="PR AUC (test)"><span className="num">{s.model.pr_auc?.toFixed(3) ?? 'n/a'}</span></Row><Row label="Brier score"><span className="num">{s.model.brier?.toFixed(3) ?? 'n/a'}</span></Row>
            </dl>
          )}
          {s.model.thresholds && (
            <div className="mt-3"><div className="eyebrow mb-1.5">Tier thresholds (predicted risk)</div>
              <ul className="m-0 list-none space-y-1.5 p-0 text-[12.5px]">
                {(reference?.tiers ?? []).slice().reverse().map((t) => <li key={t.tier} className="flex items-center justify-between gap-2"><TierBadge tier={t.tier} size="sm" /><span className="num text-ink-2">{pct(t.min_probability)}{t.max_probability === null ? ' and above' : ` to ${pct(t.max_probability)}`}{t.review_required ? ' · clinician review' : ''}</span></li>)}
                {!reference && <li className="num text-ink-2">Moderate {pct(s.model.thresholds.moderate)} · High {pct(s.model.thresholds.high)} · Critical {pct(s.model.thresholds.critical)}</li>}
              </ul></div>
          )}
        </Card>
        <Card title={<span className="inline-flex items-center gap-2"><BookOpen size={16} aria-hidden /> Knowledge base (RAG)</span>} actions={<Link to="/knowledge" className="btn btn-secondary btn-sm">Browse</Link>}>
          <dl className="m-0"><Row label="Documents"><span className="num">{num(s.knowledge_base.documents)}</span></Row><Row label="Indexed passages"><span className="num">{num(s.knowledge_base.chunks)}</span></Row><Row label="Vocabulary"><span className="num">{num(s.knowledge_base.vocabulary)} terms</span></Row><Row label="Retrieval">{s.knowledge_base.method}</Row></dl>
          <p className="mb-0 mt-3 text-[12.5px] text-ink-3">Indexed in memory at start-up from the markdown protocols. No external embedding service is used.</p>
        </Card>
        <Card title={<span className="inline-flex items-center gap-2"><Database size={16} aria-hidden /> Database</span>}>
          <dl className="m-0"><Row label="Patients"><span className="num">{num(s.database.patients)}</span></Row><Row label="Encounters"><span className="num">{num(s.database.encounters)}</span></Row><Row label="Active cohort"><span className="num">{num(s.database.active_encounters)}</span></Row>
            <Row label="Historical cohort"><span className="num">{num(s.database.historical_encounters)}</span></Row><Row label="Seeded">{fmtDateTime(s.database.seeded_at)}</Row><Row label="Server time">{fmtDateTime(s.server_time)}</Row></dl>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card title="Data provenance" subtitle="What is real and what is synthetic in this demo">
          <ul className="m-0 list-disc space-y-1.5 pl-5 text-[13px] text-ink-2">{s.data_provenance.map((p) => <li key={p}>{p}</li>)}</ul>
          <Callout className="mt-3" tone="warn">{s.disclaimer}</Callout>
        </Card>
        <Card title={<span className="inline-flex items-center gap-2"><Users size={16} aria-hidden /> Demo sign-in and appearance</span>} subtitle="There is no login. Choose a seeded staff member; the role sets navigation and review permissions."
          actions={<Segmented label="Theme" value={theme} onChange={(v) => v !== theme && toggleTheme()} options={[{ value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' }]} />}>
          <ul className="m-0 grid list-none gap-1.5 p-0 sm:grid-cols-2">
            {users.map((u) => (
              <li key={u.id}><button type="button" onClick={() => switchUser(u.id)} aria-pressed={u.id === user?.id} className="flex w-full items-center gap-2.5 rounded-xl border px-2.5 py-2 text-left hover:bg-surface-2" style={{ borderColor: u.id === user?.id ? 'var(--accent)' : 'var(--line)' }}>
                <Avatar user={u} /><span className="min-w-0 flex-1"><span className="block truncate text-[13px] font-semibold">{u.name}</span><span className="block truncate text-[11.5px] text-ink-3">{ROLE_LABEL[u.role]} · {PERSONA_LABEL[personaOf(u.role)]} view</span></span>
                {u.id === user?.id && <Badge tone="accent">Current</Badge>}</button></li>
            ))}
          </ul>
        </Card>
      </div>
    </div>
  );
}
