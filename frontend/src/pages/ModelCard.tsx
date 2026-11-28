import { Fragment } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from 'recharts';
import { FlaskConical } from 'lucide-react';
import type { ModelCard } from '../types/api';
import { api } from '../lib/api';
import { TIER_LABEL, fmtDateTime, humanize, num, pct } from '../lib/format';
import { Badge, Callout, Card, EmptyState, ErrorState, Meter, PageHeader, Skeleton } from '../components/ui';
import { AXIS, GRID, KpiTile, Legend, tip } from '../components/charts';
import { TierBadge } from '../components/risk';

const f3 = (v: number | null | undefined) => (v === null || v === undefined ? 'n/a' : v.toFixed(3));

function Charts({ m }: { m: ModelCard }) {
  const unit = { type: 'number' as const, domain: [0, 1] as [number, number], tickCount: 6, ...AXIS };
  const calMax = Math.max(...m.calibration.map((c) => Math.max(c.mean_predicted, c.observed_rate)), 0.1);
  const calTop = Math.ceil(calMax * 10) / 10;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="ROC curve" subtitle={`Area under the curve ${f3(m.metrics.roc_auc)}. The dashed line is a model with no skill.`}>
        <div style={{ height: 260 }}><ResponsiveContainer width="100%" height="100%">
          <LineChart data={m.roc_curve} margin={{ top: 6, right: 12, bottom: 14, left: -6 }}>
            <CartesianGrid {...GRID} /><XAxis dataKey="x" {...unit} label={{ value: 'False positive rate', position: 'insideBottom', offset: -8, fontSize: 11, fill: 'var(--ink-3)' }} />
            <YAxis {...unit} axisLine={false} label={{ value: 'True positive rate', angle: -90, position: 'insideLeft', offset: 18, fontSize: 11, fill: 'var(--ink-3)' }} />
            <ReferenceLine segment={[{ x: 0, y: 0 }, { x: 1, y: 1 }]} stroke="var(--series-neutral)" strokeDasharray="5 4" />
            <Tooltip cursor={{ stroke: 'var(--line-strong)' }} content={tip({ fmt: (v) => v.toFixed(3), title: (l) => `False positive rate ${Number(l).toFixed(3)}` })} />
            <Line isAnimationActive={false} type="linear" dataKey="y" name="True positive rate" stroke="var(--series-1)" strokeWidth={2} dot={false} />
          </LineChart></ResponsiveContainer></div>
      </Card>
      <Card title="Precision-recall curve" subtitle={`Average precision ${f3(m.metrics.pr_auc)}. The dashed line is the base rate, ${pct(m.metrics.prevalence)}.`}>
        <div style={{ height: 260 }}><ResponsiveContainer width="100%" height="100%">
          <LineChart data={m.pr_curve} margin={{ top: 6, right: 12, bottom: 14, left: -6 }}>
            <CartesianGrid {...GRID} /><XAxis dataKey="x" {...unit} label={{ value: 'Recall', position: 'insideBottom', offset: -8, fontSize: 11, fill: 'var(--ink-3)' }} />
            <YAxis {...unit} axisLine={false} label={{ value: 'Precision', angle: -90, position: 'insideLeft', offset: 18, fontSize: 11, fill: 'var(--ink-3)' }} />
            <ReferenceLine y={m.metrics.prevalence} stroke="var(--series-neutral)" strokeDasharray="5 4" />
            <Tooltip cursor={{ stroke: 'var(--line-strong)' }} content={tip({ fmt: (v) => v.toFixed(3), title: (l) => `Recall ${Number(l).toFixed(3)}` })} />
            <Line isAnimationActive={false} type="linear" dataKey="y" name="Precision" stroke="var(--series-1)" strokeWidth={2} dot={false} />
          </LineChart></ResponsiveContainer></div>
      </Card>
      <Card title="Calibration" subtitle={`Predicted versus observed readmission rate in ten equal-sized groups. Brier score ${f3(m.metrics.brier)}. Points on the dashed line are perfectly calibrated.`}>
        <div style={{ height: 260 }}><ResponsiveContainer width="100%" height="100%">
          <ScatterChart margin={{ top: 6, right: 12, bottom: 14, left: -6 }}>
            <CartesianGrid {...GRID} />
            <XAxis dataKey="mean_predicted" type="number" domain={[0, calTop]} tickFormatter={(v: number) => `${(v * 100).toFixed(0)}%`} {...AXIS} label={{ value: 'Mean predicted risk', position: 'insideBottom', offset: -8, fontSize: 11, fill: 'var(--ink-3)' }} />
            <YAxis dataKey="observed_rate" type="number" domain={[0, calTop]} tickFormatter={(v: number) => `${(v * 100).toFixed(0)}%`} {...AXIS} axisLine={false} label={{ value: 'Observed rate', angle: -90, position: 'insideLeft', offset: 18, fontSize: 11, fill: 'var(--ink-3)' }} />
            <ReferenceLine segment={[{ x: 0, y: 0 }, { x: calTop, y: calTop }]} stroke="var(--series-neutral)" strokeDasharray="5 4" />
            <Tooltip cursor={{ strokeDasharray: '3 3' }} content={tip({ fmt: (v) => pct(v), title: (_l, row) => `Group of ${num((row as { count: number }).count)} patients` })} />
            <Scatter isAnimationActive={false} data={m.calibration} name="Risk group" fill="var(--series-1)" line={{ stroke: 'var(--series-1)', strokeWidth: 2 }} stroke="var(--surface)" strokeWidth={2} />
          </ScatterChart></ResponsiveContainer></div>
      </Card>
      <Card title="Score distribution on the test set" subtitle="Patients in each predicted-risk band, split by what actually happened"
        actions={<Legend items={[{ label: 'Not readmitted', color: 'var(--series-1)', shape: 'square' }, { label: 'Readmitted within 30 days', color: 'var(--series-2)', shape: 'square' }]} />}>
        <div style={{ height: 260 }}><ResponsiveContainer width="100%" height="100%">
          <BarChart data={m.score_distribution.map((b) => ({ label: `${(b.bin_lower * 100).toFixed(0)}-${(b.bin_upper * 100).toFixed(0)}%`, not_readmitted: b.count - b.readmitted, readmitted: b.readmitted }))} margin={{ top: 6, right: 12, bottom: 0, left: -6 }} barCategoryGap={2}>
            <CartesianGrid {...GRID} /><XAxis dataKey="label" {...AXIS} minTickGap={18} /><YAxis {...AXIS} axisLine={false} />
            <Tooltip cursor={{ fill: 'var(--surface-2)' }} content={tip({ title: (l) => `Predicted risk ${String(l)}` })} />
            <Bar isAnimationActive={false} dataKey="not_readmitted" name="Not readmitted" stackId="a" fill="var(--series-1)" stroke="var(--surface)" strokeWidth={1} />
            <Bar isAnimationActive={false} dataKey="readmitted" name="Readmitted within 30 days" stackId="a" fill="var(--series-2)" stroke="var(--surface)" strokeWidth={1} radius={[4, 4, 0, 0]} />
          </BarChart></ResponsiveContainer></div>
      </Card>
    </div>
  );
}

export default function ModelCardPage() {
  const q = useQuery({ queryKey: ['model-card'], queryFn: api.modelCard, staleTime: 300_000 });
  if (q.isError && !q.data) {
    return (<div><PageHeader eyebrow="Transparency" title="Model card" />
      <Card><ErrorState error={q.error} onRetry={() => void q.refetch()} /><EmptyState icon={<FlaskConical size={22} aria-hidden />} title="Is the model trained?" body="If the artifact is missing, run scripts/train_model.py in the backend, then reload." /></Card></div>);
  }
  if (!q.data) return <div className="space-y-4"><Skeleton style={{ height: 90 }} /><Skeleton style={{ height: 120 }} /><Skeleton style={{ height: 320 }} /></div>;
  const m = q.data;
  const fairGroups = [...new Set(m.fairness.map((f) => f.attribute))];
  const maxImp = Math.max(...m.global_importance.map((g) => g.importance_pct), 1);
  return (
    <div>
      <PageHeader eyebrow="Transparency" title="Model card" description={<>{m.algorithm}. Version <span className="num">{m.model_version}</span>, trained {fmtDateTime(m.trained_at)}. Every number on this page was computed by the training script on the held-out test split; none is typed in.</>} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        <KpiTile label="ROC AUC" value={f3(m.metrics.roc_auc)} sub="Discrimination (0.5 is chance)" emphasis />
        <KpiTile label="PR AUC" value={f3(m.metrics.pr_auc)} sub={`Base rate ${pct(m.metrics.prevalence)}`} />
        <KpiTile label="Brier score" value={f3(m.metrics.brier)} sub="Calibration, lower is better" />
        <KpiTile label="Log loss" value={f3(m.metrics.log_loss)} sub="Lower is better" />
        <KpiTile label="Test encounters" value={num(m.metrics.n_test)} sub="Unseen patients" />
        <KpiTile label="Readmitted in test" value={pct(m.metrics.prevalence)} sub="Observed 30-day rate" />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card className="xl:col-span-2" title="Risk tiers on unseen patients" subtitle={m.tier_policy} flush>
          <div className="overflow-x-auto"><table className="table">
            <thead><tr><th>Tier</th><th className="text-right">Predicted risk range</th><th className="text-right">Share of patients</th><th className="text-right">Observed readmission</th><th>Lift versus average</th></tr></thead>
            <tbody>{[...m.tiers].reverse().map((t) => (
              <tr key={t.tier}><td><TierBadge tier={t.tier} /></td><td className="num text-right">{pct(t.min_probability)} {t.max_probability === null ? 'and above' : `to ${pct(t.max_probability)}`}</td><td className="num text-right">{t.share_pct.toFixed(1)}%</td>
                <td className="num text-right font-semibold">{pct(t.observed_rate)}</td><td className="min-w-[160px]"><div className="flex items-center gap-2"><Meter value={t.lift} max={Math.max(...m.tiers.map((x) => x.lift))} color={`var(--tier-${t.tier})`} label={`${TIER_LABEL[t.tier]} lift`} /><span className="num w-12 text-right font-semibold">{t.lift.toFixed(2)}x</span></div></td></tr>))}</tbody>
          </table></div>
        </Card>
        <Card title="Benchmarks" subtitle="Same test split">
          <ul className="m-0 list-none space-y-2.5 p-0">{m.benchmarks.map((b) => (
            <li key={b.name} className="rounded-xl border px-3 py-2" style={{ borderColor: b.deployed ? 'var(--accent)' : 'var(--line)' }}>
              <div className="flex items-center justify-between gap-2 text-[13px] font-semibold"><span>{b.name}</span>{b.deployed && <Badge tone="accent">Deployed</Badge>}</div>
              <div className="mt-1 flex gap-3 text-[12px] text-ink-2 num"><span>ROC AUC <b className="text-ink">{f3(b.roc_auc)}</b></span><span>PR AUC <b className="text-ink">{f3(b.pr_auc)}</b></span><span>Brier <b className="text-ink">{f3(b.brier)}</b></span></div></li>))}</ul>
          <p className="mt-3 text-[12px] text-ink-3">The deployed model is chosen for exact, additive explanations per patient, not only for accuracy.</p>
        </Card>
      </div>

      <div className="mt-4"><Charts m={m} /></div>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card title="What the model relies on" subtitle={`Global importance: ${m.explanation_method}`}>
          <ul className="m-0 list-none space-y-2 p-0">{m.global_importance.slice(0, 14).map((g) => (
            <li key={g.feature} className="grid grid-cols-[minmax(0,190px)_1fr_48px] items-center gap-3 text-[12.5px]"><span className="truncate" title={g.label}><span className="font-semibold">{g.label}</span> <span className="text-ink-3">{humanize(g.category)}</span></span>
              <Meter value={g.importance_pct} max={maxImp} color="var(--series-1)" label={`${g.label} importance`} /><span className="num text-right">{g.importance_pct.toFixed(1)}%</span></li>))}</ul>
        </Card>
        <Card title="Operating points" subtitle="What flagging at each tier threshold means on the test set" flush>
          <div className="overflow-x-auto"><table className="table">
            <thead><tr><th>Threshold</th><th className="text-right">Flagged</th><th className="text-right">Recall</th><th className="text-right">Precision</th><th className="text-right">Specificity</th><th className="text-right">F1</th><th className="text-right">TP / FP / FN / TN</th></tr></thead>
            <tbody>{m.confusion.map((c) => (<tr key={c.label}><td><span className="font-semibold">{c.label}</span><div className="text-[11.5px] text-ink-3 num">risk at or above {pct(c.threshold)}</div></td><td className="num text-right">{c.flagged_pct.toFixed(1)}%</td><td className="num text-right">{pct(c.recall)}</td>
              <td className="num text-right">{pct(c.precision)}</td><td className="num text-right">{pct(c.specificity)}</td><td className="num text-right">{c.f1.toFixed(3)}</td><td className="num text-right text-ink-2">{num(c.tp)} / {num(c.fp)} / {num(c.fn)} / {num(c.tn)}</td></tr>))}</tbody>
          </table></div>
          <p className="px-5 pb-4 pt-2 text-[12px] text-ink-3">Recall is the share of real readmissions that the tier catches. Precision is the share of flagged patients who were readmitted.</p>
        </Card>
      </div>

      <Card className="mt-4" title="Performance across patient groups" subtitle="Fairness slices on the test set. Compare discrimination and flag rates between groups; small groups are noisy." flush>
        <div className="overflow-x-auto"><table className="table">
          <thead><tr><th>Group</th><th className="text-right">Patients</th><th className="text-right">Observed rate</th><th className="text-right">Mean predicted</th><th className="text-right">ROC AUC</th><th className="text-right">Flagged high or critical</th><th className="text-right">Recall</th><th className="text-right">Precision</th></tr></thead>
          <tbody>{fairGroups.map((a) => (
            <Fragment key={a}>
              <tr><td colSpan={8} className="!border-b-0 !pb-0 !pt-3"><span className="eyebrow">{humanize(a)}</span></td></tr>
              {m.fairness.filter((f) => f.attribute === a).map((f) => (
                <tr key={`${a}-${f.group}`}><td className="font-semibold">{f.group}</td><td className="num text-right">{num(f.n)}</td><td className="num text-right">{pct(f.prevalence)}</td><td className="num text-right">{pct(f.mean_predicted)}</td>
                  <td className="num text-right">{f.roc_auc === null ? <span className="text-ink-3" title="Too few patients for a stable estimate">too few</span> : f3(f.roc_auc)}</td><td className="num text-right">{f.flagged_pct.toFixed(1)}%</td><td className="num text-right">{pct(f.recall)}</td><td className="num text-right">{pct(f.precision)}</td></tr>))}
            </Fragment>))}</tbody>
        </table></div>
      </Card>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card title="Training data">
          <dl className="m-0 space-y-1.5 text-[13px]">
            {([['Dataset', m.dataset.name], ['Encounters in source', num(m.dataset.n_encounters_raw)], ['Encounters used', num(m.dataset.n_encounters_used)], ['Patients', num(m.dataset.n_patients)], ['Train / validation / test', `${num(m.dataset.n_train)} / ${num(m.dataset.n_validation)} / ${num(m.dataset.n_test)}`], ['Split', m.dataset.split], ['Target', m.dataset.target], ['Positive rate', pct(m.dataset.positive_rate)]] as [string, string][]).map(([l, v]) => (
              <div key={l} className="flex justify-between gap-4 border-b border-line py-1"><dt className="shrink-0 text-ink-3">{l}</dt><dd className="m-0 text-right font-medium">{v}</dd></div>))}
          </dl>
          {m.dataset.exclusions.length > 0 && <><div className="eyebrow mb-1 mt-3">Exclusions</div><ul className="m-0 list-disc space-y-0.5 pl-5 text-[12.5px] text-ink-2">{m.dataset.exclusions.map((x) => <li key={x}>{x}</li>)}</ul></>}
          <p className="mt-3 break-all text-[12px] text-ink-3">Source: {m.dataset.source_url}</p>
        </Card>
        <Card title="Intended use"><p className="m-0 text-[13.5px] leading-relaxed text-ink-2">{m.intended_use}</p>
          <Callout className="mt-3" tone="warn" title="Decision support only">The score prioritises attention. It does not diagnose, and a clinician reviews every high and critical flag.</Callout></Card>
        <Card title="Limitations"><ul className="m-0 list-disc space-y-1.5 pl-5 text-[13px] text-ink-2">{m.limitations.map((l) => <li key={l}>{l}</li>)}</ul></Card>
      </div>
    </div>
  );
}
