import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, LoaderCircle, Plus, RotateCcw, Trash2 } from 'lucide-react';
import type { EncounterDetail, FeatureSpec, MedStatus, PatientFeatures } from '../../types/api';
import { api } from '../../lib/api';
import { pct } from '../../lib/format';
import { useSession } from '../../lib/session';
import { Button, Callout, Card, ErrorState, Skeleton, useDebounced } from '../../components/ui';
import { DriverWaterfall, TierBadge } from '../../components/risk';

type Values = Partial<PatientFeatures>;

/** One control per what-if-editable feature, built from the server's feature schema. */
export function FeatureControl({ spec, value, onChange, medNames }: { spec: FeatureSpec; value: unknown; onChange: (v: unknown) => void; medNames: string[] }) {
  if (spec.type === 'int') {
    const min = spec.min ?? 0;
    const max = spec.max ?? 20;
    const v = typeof value === 'number' ? value : Number(spec.default ?? min);
    return (
      <div>
        <div className="flex items-center justify-between gap-2"><label htmlFor={`f-${spec.key}`} className="label !mb-0">{spec.label}</label>
          <input type="number" className="input num !w-[68px] !py-1 text-right" min={min} max={max} value={v} aria-label={`${spec.label} value`} onChange={(e) => onChange(Math.max(min, Math.min(max, Number(e.target.value) || min)))} /></div>
        <input id={`f-${spec.key}`} type="range" className="mt-1.5 w-full accent-[var(--accent)]" min={min} max={max} value={v} onChange={(e) => onChange(Number(e.target.value))} />
        <div className="flex justify-between text-[10.5px] text-ink-3 num"><span>{min}</span><span>{max}</span></div>
      </div>
    );
  }
  if (spec.type === 'bool') {
    return (
      <label className="flex cursor-pointer items-center justify-between gap-3"><span className="label !mb-0">{spec.label}</span>
        <input type="checkbox" className="h-4 w-4 accent-[var(--accent)]" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} /></label>
    );
  }
  if (spec.type === 'medications') {
    const meds = (value ?? {}) as Record<string, MedStatus>;
    const unused = medNames.filter((n) => !(n in meds));
    return (
      <div>
        <span className="label">{spec.label}</span>
        <ul className="m-0 list-none space-y-1.5 p-0">
          {Object.entries(meds).map(([name, st]) => (
            <li key={name} className="flex items-center gap-1.5">
              <span className="min-w-0 flex-1 truncate text-[13px] font-medium">{name}</span>
              <select className="input !w-[150px] !py-1 text-[12.5px]" aria-label={`${name} status`} value={st} onChange={(e) => onChange({ ...meds, [name]: e.target.value as MedStatus })}>
                <option value="Steady">Continued, no change</option><option value="Up">Dose increased</option><option value="Down">Dose decreased</option></select>
              <button type="button" className="btn btn-ghost btn-sm" aria-label={`Remove ${name}`} onClick={() => { const n = { ...meds }; delete n[name]; onChange(n); }}><Trash2 size={13} aria-hidden /></button>
            </li>
          ))}
          {Object.keys(meds).length === 0 && <li className="text-[12.5px] text-ink-3">No diabetes medication.</li>}
        </ul>
        {unused.length > 0 && (
          <div className="mt-1.5 flex items-center gap-1.5"><Plus size={13} className="text-ink-3" aria-hidden />
            <select className="input !py-1 text-[12.5px]" aria-label="Add a medication" value="" onChange={(e) => e.target.value && onChange({ ...meds, [e.target.value]: 'Steady' })}>
              <option value="">Add a medication...</option>{unused.map((n) => <option key={n} value={n}>{n}</option>)}</select></div>
        )}
      </div>
    );
  }
  if (spec.type === 'category' && spec.choices) {
    return (
      <div><label htmlFor={`f-${spec.key}`} className="label">{spec.label}</label>
        <select id={`f-${spec.key}`} className="input" value={String(value ?? '')} onChange={(e) => { const c = spec.choices!.find((x) => String(x.value) === e.target.value); onChange(c ? c.value : e.target.value); }}>
          {spec.choices.map((c) => <option key={String(c.value)} value={String(c.value)}>{c.label}</option>)}</select></div>
    );
  }
  return (
    <div><label htmlFor={`f-${spec.key}`} className="label">{spec.label}</label>
      <input id={`f-${spec.key}`} className="input" value={value === null || value === undefined ? '' : String(value)} onChange={(e) => onChange(e.target.value || null)} /></div>
  );
}

export function WhatIfTab({ d }: { d: EncounterDetail }) {
  const { reference } = useSession();
  const [values, setValues] = useState<Values>(d.features);
  useEffect(() => setValues(d.features), [d.features]);
  const specs = useMemo(() => (reference?.feature_schema ?? []).filter((s) => s.what_if_editable), [reference]);
  const medNames = useMemo(() => (reference?.medications ?? []).map((m) => m.name), [reference]);

  const overrides = useMemo(() => {
    const o: Record<string, unknown> = {};
    for (const s of specs) if (JSON.stringify(values[s.key]) !== JSON.stringify(d.features[s.key])) o[s.key] = values[s.key];
    return o as Values;
  }, [values, specs, d.features]);
  const debounced = useDebounced(overrides, 280);
  const q = useQuery({
    queryKey: ['what-if', d.encounter.id, debounced],
    queryFn: () => api.whatIf({ encounter_id: d.encounter.id, overrides: debounced }),
    placeholderData: (prev) => prev,
  });
  const r = q.data;
  const changed = Object.keys(overrides).length;
  const better = r ? r.delta_probability < -1e-6 : false;
  const worse = r ? r.delta_probability > 1e-6 : false;

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <Card title="Adjust the scenario" subtitle="Move a control and the model re-scores this patient immediately. Nothing is saved."
        actions={<Button size="sm" variant="ghost" disabled={!changed} icon={<RotateCcw size={13} aria-hidden />} onClick={() => setValues(d.features)}>Reset</Button>}>
        {!reference ? <Skeleton style={{ height: 320 }} /> : specs.length === 0 ? <p className="text-[13px] text-ink-3">The feature schema lists no adjustable inputs.</p> : (
          <div className="grid gap-x-6 gap-y-4 sm:grid-cols-2">
            {specs.map((s) => (
              <div key={s.key} className={s.type === 'medications' ? 'sm:col-span-2' : undefined} title={s.help}>
                <FeatureControl spec={s} value={values[s.key]} medNames={medNames} onChange={(v) => setValues((x) => ({ ...x, [s.key]: v }))} />
              </div>
            ))}
          </div>
        )}
      </Card>

      <div className="space-y-4">
        <Card title="Scenario result" actions={q.isFetching ? <span className="inline-flex items-center gap-1.5 text-[12px] text-ink-3"><LoaderCircle size={13} className="animate-spin" aria-hidden /> Re-scoring</span> : undefined}>
          {q.isError && !r ? <ErrorState error={q.error} onRetry={() => void q.refetch()} compact /> : !r ? <Skeleton style={{ height: 130 }} /> : (
            <div aria-live="polite">
              <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-3">
                <div className="rounded-xl bg-surface-2 px-4 py-3"><div className="eyebrow">Current</div><div className="display num text-[34px] font-semibold leading-tight">{pct(r.baseline.probability)}</div><TierBadge tier={r.baseline.tier} size="sm" /></div>
                <ArrowRight size={20} className="text-ink-3" aria-hidden />
                <div className="rounded-xl px-4 py-3 ring-1 ring-line-strong" style={{ background: better ? 'var(--tier-low-bg)' : worse ? 'var(--tier-critical-bg)' : 'var(--surface-2)' }}>
                  <div className="eyebrow">Scenario</div><div className="display num text-[34px] font-semibold leading-tight">{pct(r.scenario.probability)}</div><TierBadge tier={r.scenario.tier} size="sm" /></div>
              </div>
              <p className="mt-3 text-[13.5px]">
                {changed === 0 ? 'Change an input on the left to explore how the score responds.' : (
                  <><b className="num">{r.delta_probability > 0 ? '+' : ''}{(r.delta_probability * 100).toFixed(1)} percentage points</b> ({r.relative_change_pct > 0 ? '+' : ''}{r.relative_change_pct.toFixed(0)}% relative){better ? ', a lower predicted risk' : worse ? ', a higher predicted risk' : ', no material change'}.
                    {r.tier_changed && <> The tier would move from <b>{r.baseline.tier}</b> to <b>{r.scenario.tier}</b>.</>}</>
                )}
              </p>
              {r.changes.length > 0 && (
                <ul className="m-0 mt-2 list-none space-y-1 p-0 text-[12.5px]">
                  {r.changes.map((c) => <li key={c.feature} className="flex flex-wrap items-center gap-1.5"><span className="font-semibold">{c.label}</span><span className="chip">{c.before}</span><ArrowRight size={11} className="text-ink-3" aria-label="changes to" /><span className="chip" style={{ borderColor: 'var(--accent)' }}>{c.after}</span></li>)}
                </ul>
              )}
            </div>
          )}
          <Callout className="mt-3">The simulator shows how the statistical model responds to different inputs. It is an association, not proof that changing the factor would change the outcome.</Callout>
        </Card>
        <Card title="Drivers in the scenario" subtitle="How each factor contributes once the changes are applied">
          {r ? <DriverWaterfall drivers={r.scenario.drivers} compact /> : <Skeleton style={{ height: 200 }} />}
        </Card>
      </div>
    </div>
  );
}
