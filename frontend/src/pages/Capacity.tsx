import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { BedDouble, LoaderCircle, RotateCcw } from 'lucide-react';
import type { CapacityParams, CapacityScenario, RiskTier } from '../types/api';
import { api } from '../lib/api';
import { TIERS, TIER_LABEL, money, num, pct } from '../lib/format';
import { useSession } from '../lib/session';
import { Button, Callout, Card, ErrorState, PageHeader, Segmented, Skeleton, cx, useDebounced } from '../components/ui';
import { AXIS, GRID, KpiTile, tip } from '../components/charts';
import { tierColor } from '../components/risk';

type Resolved = Required<CapacityParams>;
type Measure = 'bed_days_avoided' | 'readmissions_avoided' | 'net_savings';

function Slider({ label, value, min, max, step, format, onChange, hint }: { label: string; value: number; min: number; max: number; step: number; format: (v: number) => string; onChange: (v: number) => void; hint?: string }) {
  const id = `cap-${label.replace(/\W+/g, '-')}`;
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2"><label htmlFor={id} className="label !mb-0">{label}</label><span className="num text-[13.5px] font-semibold">{format(value)}</span></div>
      <input id={id} type="range" className="mt-1 w-full accent-[var(--accent)]" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} aria-valuetext={format(value)} />
      {hint && <p className="m-0 text-[11.5px] text-ink-3">{hint}</p>}
    </div>
  );
}

function ScenarioColumn({ title, s, currency, note, accent }: { title: string; s: CapacityScenario; currency: string; note: string; accent?: boolean }) {
  const rows: [string, string][] = [['Readmissions avoided', num(s.readmissions_avoided, 1)], ['Bed-days avoided', num(s.bed_days_avoided, 0)], ['Average beds freed', num(s.beds_freed, 2)], ['Cost avoided', money(s.cost_avoided, currency)],
    ['Programme cost', money(s.programme_cost, currency)], ['Net savings', money(s.net_savings, currency)], ['Return on investment', s.roi === null ? 'n/a' : `${(s.roi * 100).toFixed(0)}%`]];
  return (
    <div className={cx('rounded-xl border p-3.5', accent ? 'border-accent bg-accent-soft' : 'border-line')}>
      <div className="text-[13.5px] font-semibold">{title}</div><p className="mb-2 mt-0.5 text-[12px] text-ink-3">{note}</p>
      <dl className="m-0 space-y-1 text-[13px]">{rows.map(([l, v]) => <div key={l} className="flex justify-between gap-3"><dt className="text-ink-2">{l}</dt><dd className="num m-0 font-semibold">{v}</dd></div>)}</dl>
    </div>
  );
}

export default function Capacity() {
  const { reference } = useSession();
  const [params, setParams] = useState<Resolved | null>(null);
  const [defaults, setDefaults] = useState<Resolved | null>(null);
  const [measure, setMeasure] = useState<Measure>('bed_days_avoided');
  const estimate = useQuery({ queryKey: ['capacity-estimate'], queryFn: () => api.capacityEstimate() });
  useEffect(() => { if (estimate.data && !params) { setParams(estimate.data.params); setDefaults(estimate.data.params); } }, [estimate.data, params]);
  const debounced = useDebounced(params, 250);
  const sim = useQuery({ queryKey: ['capacity-sim', debounced], queryFn: () => api.capacitySimulate(debounced!), enabled: debounced !== null, placeholderData: (p) => p });
  const r = sim.data ?? estimate.data;
  const set = <K extends keyof Resolved>(k: K, v: Resolved[K]) => setParams((p) => (p ? { ...p, [k]: v } : p));

  if (estimate.isError && !r) return <div><PageHeader eyebrow="Operations" title="Capacity planner" /><Card><ErrorState error={estimate.error} onRetry={() => void estimate.refetch()} /></Card></div>;
  if (!r || !params) return <div className="space-y-4"><Skeleton style={{ height: 90 }} /><Skeleton style={{ height: 420 }} /></div>;
  const cur = r.currency;
  const s = r.scenario;
  const fmtMeasure = (v: number) => (measure === 'net_savings' ? money(v, cur) : num(v, measure === 'readmissions_avoided' ? 1 : 0));
  const toggleTier = (t: RiskTier) => { const has = params.target_tiers.includes(t); const next = has ? params.target_tiers.filter((x) => x !== t) : [...params.target_tiers, t]; if (next.length) set('target_tiers', next); };

  return (
    <div>
      <PageHeader eyebrow="Operations" title="Capacity planner" description="What a transitional-care programme could mean for beds and cost. Expected readmissions come from the model's risk scores; every other number is a planning assumption you can change."
        actions={sim.isFetching ? <span className="inline-flex items-center gap-1.5 text-[12.5px] text-ink-3"><LoaderCircle size={14} className="animate-spin" aria-hidden /> Recalculating</span> : undefined} />
      <Callout tone="warn" className="mb-4" title="An estimate built on assumptions">The relative risk reduction, costs and bed counts are assumptions, not measured effects. Use this to size a programme, not to report savings.</Callout>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4" aria-live="polite">
        <KpiTile label="Readmissions avoided" value={num(s.readmissions_avoided, 1)} sub={`of ${num(r.baseline_readmissions, 1)} expected over ${params.horizon_days} days`} emphasis />
        <KpiTile label="Bed-days avoided" value={num(s.bed_days_avoided, 0)} icon={<BedDouble size={15} aria-hidden />} sub={`${num(s.beds_freed, 2)} beds freed on average · baseline ${num(r.baseline_bed_days, 0)} bed-days`} />
        <KpiTile label="Net savings" value={money(s.net_savings, cur)} sub={`${money(s.cost_avoided, cur)} avoided less ${money(s.programme_cost, cur)} programme cost`} />
        <KpiTile label="Return on investment" value={s.roi === null ? 'n/a' : `${(s.roi * 100).toFixed(0)}%`} sub={`${num(r.targeted_patients)} of ${num(r.patients_in_scope)} patients targeted`} />
      </div>

      <div className="mt-4 grid items-start gap-4 xl:grid-cols-[minmax(0,4fr)_minmax(0,8fr)]">
        <Card title="What-if controls" subtitle="Assumptions" actions={<Button size="sm" variant="ghost" icon={<RotateCcw size={13} aria-hidden />} onClick={() => defaults && setParams(defaults)}>Reset</Button>}>
          <div className="space-y-4">
            <div><label className="label" htmlFor="cap-dept">Department</label>
              <select id="cap-dept" className="input" value={params.department ?? ''} onChange={(e) => set('department', e.target.value || null)}><option value="">Whole hospital</option>{(reference?.departments ?? []).map((d) => <option key={d.name}>{d.name}</option>)}</select></div>
            <fieldset className="m-0 border-0 p-0"><legend className="label">Risk tiers the programme targets</legend>
              <div className="flex flex-wrap gap-1.5">{[...TIERS].reverse().map((t) => { const on = params.target_tiers.includes(t); return (
                <label key={t} className={cx('flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12.5px] font-semibold', on ? 'border-accent bg-accent-soft' : 'border-line text-ink-3')}>
                  <input type="checkbox" className="sr-only" checked={on} onChange={() => toggleTier(t)} /><span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: tierColor(t), opacity: on ? 1 : 0.4 }} aria-hidden />{TIER_LABEL[t]}</label>); })}</div></fieldset>
            <Slider label="Planning horizon" value={params.horizon_days} min={7} max={365} step={1} format={(v) => `${v} days`} onChange={(v) => set('horizon_days', v)} />
            <Slider label="Programme coverage" value={params.coverage} min={0} max={1} step={0.05} format={(v) => pct(v, 0)} onChange={(v) => set('coverage', v)} hint="Share of targeted patients who actually receive it." />
            <Slider label="Relative risk reduction" value={params.relative_risk_reduction} min={0} max={0.6} step={0.01} format={(v) => pct(v, 0)} onChange={(v) => set('relative_risk_reduction', v)} hint="Assumed effect for a covered patient." />
            <Slider label="Length of a readmission stay" value={params.avg_readmission_los_days} min={1} max={14} step={0.1} format={(v) => `${v.toFixed(1)} days`} onChange={(v) => set('avg_readmission_los_days', v)} />
            <Slider label="Cost per bed-day" value={params.cost_per_bed_day} min={0} max={Math.max(5000, (defaults?.cost_per_bed_day ?? 0) * 3)} step={50} format={(v) => money(v, cur)} onChange={(v) => set('cost_per_bed_day', v)} />
            <Slider label="Programme cost per patient" value={params.intervention_cost_per_patient} min={0} max={1000} step={10} format={(v) => money(v, cur)} onChange={(v) => set('intervention_cost_per_patient', v)} />
          </div>
        </Card>

        <div className="space-y-4">
          <Card title="Sensitivity to coverage" subtitle="How the result changes as more of the targeted patients are reached, holding everything else fixed"
            actions={<Segmented label="Measure" value={measure} onChange={setMeasure} options={[{ value: 'bed_days_avoided', label: 'Bed-days' }, { value: 'readmissions_avoided', label: 'Readmissions' }, { value: 'net_savings', label: 'Net savings' }]} />}>
            <div style={{ height: 250 }}><ResponsiveContainer width="100%" height="100%">
              <BarChart data={r.sensitivity.map((p) => ({ ...p, label: pct(p.coverage, 0) }))} margin={{ top: 8, right: 8, bottom: 14, left: 4 }}>
                <CartesianGrid {...GRID} /><XAxis dataKey="label" {...AXIS} label={{ value: 'Programme coverage', position: 'insideBottom', offset: -8, fontSize: 11, fill: 'var(--ink-3)' }} />
                <YAxis {...AXIS} axisLine={false} width={64} tickFormatter={(v: number) => (measure === 'net_savings' ? money(v, cur) : num(v))} />
                <ReferenceLine y={0} stroke="var(--line-strong)" />
                <Tooltip cursor={{ fill: 'var(--surface-2)' }} content={tip({ fmt: fmtMeasure, title: (l) => `Coverage ${String(l)}` })} />
                <Bar isAnimationActive={false} dataKey={measure} name={measure === 'net_savings' ? 'Net savings' : measure === 'bed_days_avoided' ? 'Bed-days avoided' : 'Readmissions avoided'} fill="var(--series-1)" radius={[4, 4, 0, 0]} maxBarSize={34} />
              </BarChart></ResponsiveContainer></div>
            <p className="mt-1 text-[12px] text-ink-3">Current setting: {pct(params.coverage, 0)} coverage.</p>
          </Card>
          <Card title="Simulated programme versus plans already approved">
            <div className="grid gap-3 md:grid-cols-2">
              <ScenarioColumn accent title="Simulated programme" s={s} currency={cur} note="The assumptions on the left applied to the targeted tiers." />
              <ScenarioColumn title="Plans approved today" s={r.current_plans} currency={cur} note={`${num(r.current_plans.patients_with_active_plan)} patients have an approved plan; each intervention carries its assumed effect from the catalog.`} />
            </div>
          </Card>
        </div>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[minmax(0,8fr)_minmax(0,4fr)]">
        <Card title="By department" subtitle="Bed occupancy is a synthetic baseline; the projection releases the beds freed by avoided readmissions" flush>
          <div className="overflow-x-auto"><table className="table">
            <thead><tr><th>Department</th><th className="text-right">Beds</th><th className="text-right">Patients</th><th className="text-right">Targeted</th><th className="text-right">Expected readm.</th><th className="text-right">Avoided</th><th className="text-right">Bed-days</th><th className="text-right">Cost avoided</th><th>Occupancy now to projected</th></tr></thead>
            <tbody>{r.by_department.map((d) => (
              <tr key={d.department}><td className="font-semibold">{d.department}</td><td className="num text-right">{d.beds}</td><td className="num text-right">{d.patients}</td><td className="num text-right">{d.targeted_patients}</td><td className="num text-right">{d.baseline_readmissions.toFixed(1)}</td>
                <td className="num text-right font-semibold">{d.readmissions_avoided.toFixed(1)}</td><td className="num text-right">{d.bed_days_avoided.toFixed(0)}</td><td className="num text-right">{money(d.cost_avoided, cur)}</td>
                <td className="min-w-[170px]"><div className="relative h-2 overflow-hidden rounded-full bg-surface-3" aria-hidden><div className="absolute inset-y-0 left-0 rounded-full" style={{ width: `${d.baseline_occupancy * 100}%`, background: 'var(--series-neutral)', opacity: 0.45 }} /><div className="absolute inset-y-0 left-0 rounded-full" style={{ width: `${d.projected_occupancy * 100}%`, background: 'var(--series-1)' }} /></div>
                  <div className="mt-0.5 text-[11.5px] text-ink-2 num">{pct(d.baseline_occupancy)} to {pct(d.projected_occupancy)}</div></td></tr>))}
              {r.by_department.length === 0 && <tr><td colSpan={9} className="py-6 text-center text-ink-3">No active patients in scope.</td></tr>}</tbody>
          </table></div>
        </Card>
        <div className="space-y-4">
          <Card title="By risk tier">
            <ul className="m-0 list-none space-y-2 p-0 text-[13px]">{[...r.by_tier].sort((a, b) => TIERS.indexOf(a.tier) - TIERS.indexOf(b.tier)).map((t) => (
              <li key={t.tier} className="flex items-center justify-between gap-2"><span className="inline-flex items-center gap-1.5 font-semibold"><span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: tierColor(t.tier) }} aria-hidden />{TIER_LABEL[t.tier]}</span>
                <span className="num text-ink-2">{t.patients} pts · {t.baseline_readmissions.toFixed(1)} expected · <b className="text-ink">{t.readmissions_avoided.toFixed(1)} avoided</b></span></li>))}</ul>
          </Card>
          <Card title="Assumptions used" subtitle="Echoed by the server for this calculation">
            <ul className="m-0 list-disc space-y-1 pl-5 text-[12.5px] text-ink-2">{r.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
          </Card>
        </div>
      </div>
    </div>
  );
}
