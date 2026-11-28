import { useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Download, FileText, LoaderCircle, Upload, UserPlus } from 'lucide-react';
import type { CsvUploadResult, EncounterStatus, FeatureSpec, Language, PatientCreate, PatientFeatures } from '../types/api';
import { ApiRequestError, api } from '../lib/api';
import { TIERS, TIER_LABEL, pct } from '../lib/format';
import { useSession } from '../lib/session';
import { Button, Callout, Card, ErrorState, Field, PageHeader, Segmented, Skeleton, Tabs, cx, useDebounced, useToast } from '../components/ui';
import { DriverChips, TierBadge, tierColor } from '../components/risk';
import { FeatureControl } from './encounter/WhatIfTab';

const GROUPS: { title: string; keys: (keyof PatientFeatures)[] }[] = [
  { title: 'Admission and stay', keys: ['admission_type_id', 'admission_source_id', 'discharge_disposition_id', 'time_in_hospital', 'payer_code', 'medical_specialty'] },
  { title: 'Diagnoses (ICD-9)', keys: ['diag_1', 'diag_2', 'diag_3', 'number_diagnoses'] },
  { title: 'Prior utilisation and this stay', keys: ['number_inpatient', 'number_emergency', 'number_outpatient', 'num_lab_procedures', 'num_procedures', 'num_medications'] },
  { title: 'Labs and diabetes medication', keys: ['a1c_result', 'max_glu_serum', 'medications', 'med_change', 'diabetes_med'] },
];
const IDENTITY_KEYS: (keyof PatientFeatures)[] = ['race', 'gender', 'age_band'];

function ageBand(age: number): string {
  const lo = Math.min(90, Math.max(0, Math.floor(age / 10) * 10));
  return `[${lo}-${lo + 10})`;
}

function ManualForm() {
  const { reference } = useSession();
  const nav = useNavigate();
  const toast = useToast();
  const [id, setId] = useState({ first_name: '', last_name: '', age: '', gender: '', race: '', preferred_language: 'en' as Language, phone: '', email: '', lives_alone: false, has_caregiver: true, transport_barrier: false });
  const [status, setStatus] = useState<EncounterStatus>('inpatient');
  const [department, setDepartment] = useState('');
  const [coordinator, setCoordinator] = useState('');
  const [features, setFeatures] = useState<Partial<PatientFeatures>>({});
  const [touched, setTouched] = useState(false);
  const [serverFields, setServerFields] = useState<Record<string, string>>({});

  const schema = reference?.feature_schema ?? [];
  const specByKey = useMemo(() => new Map(schema.map((s) => [s.key, s])), [schema]);
  const valueOf = (s: FeatureSpec) => (s.key in features ? features[s.key] : s.default);
  const age = Number(id.age);
  const errors: Record<string, string> = {};
  if (!id.age || !Number.isFinite(age) || age < 0 || age > 120) errors.age = 'Enter an age between 0 and 120.';
  if (!id.gender) errors.gender = 'Choose a gender.';
  if (id.email && !/^\S+@\S+\.\S+$/.test(id.email)) errors.email = 'This does not look like an email address.';
  for (const k of ['diag_1', 'diag_2', 'diag_3'] as const) {
    const v = features[k];
    if (v && !/^([VE]?\d{1,3})(\.\d{1,2})?$/i.test(v)) errors[k] = 'Use an ICD-9 code such as 428 or 250.02.';
  }
  const valid = Object.keys(errors).length === 0;

  const scoringFeatures = useMemo<Partial<PatientFeatures> | null>(() => (errors.age || errors.gender ? null : { ...features, gender: id.gender, race: id.race || undefined, age_band: ageBand(age) }),
    // eslint-disable-next-line
    [features, id.gender, id.race, id.age]);
  const debounced = useDebounced(scoringFeatures, 350);
  const preview = useQuery({ queryKey: ['score-preview', debounced], queryFn: () => api.score(debounced!), enabled: debounced !== null && !errors.diag_1 && !errors.diag_2 && !errors.diag_3, placeholderData: (p) => p, retry: false });

  const create = useMutation({
    mutationFn: () => {
      const body: PatientCreate = {
        age, gender: id.gender, features,
        first_name: id.first_name.trim() || undefined, last_name: id.last_name.trim() || undefined, race: id.race || undefined, preferred_language: id.preferred_language,
        phone: id.phone.trim() || undefined, email: id.email.trim() || undefined, lives_alone: id.lives_alone, has_caregiver: id.has_caregiver, transport_barrier: id.transport_barrier,
        department: department || undefined, status, coordinator_id: coordinator ? Number(coordinator) : undefined,
      };
      return api.createPatient(body);
    },
    onSuccess: (d) => { toast.success(`${d.patient.name} added and scored`, d.risk ? `${TIER_LABEL[d.risk.tier]} risk, ${pct(d.risk.probability, 0)}. A rules-based plan was drafted.` : undefined); nav(`/encounters/${d.encounter.id}`); },
    onError: (e) => { setServerFields(e instanceof ApiRequestError ? e.fields : {}); toast.error('The patient was not saved', e); },
  });
  const set = <K extends keyof typeof id>(k: K, v: (typeof id)[K]) => setId((x) => ({ ...x, [k]: v }));
  const show = (k: string) => (touched ? errors[k] : undefined);
  const medNames = (reference?.medications ?? []).map((m) => m.name);
  const groupedKeys = new Set([...GROUPS.flatMap((g) => g.keys), ...IDENTITY_KEYS]);
  const other = schema.filter((s) => !groupedKeys.has(s.key));

  if (!reference) return <Skeleton style={{ height: 480 }} />;
  return (
    <form className="grid items-start gap-4 xl:grid-cols-[minmax(0,8fr)_minmax(0,4fr)]" noValidate onSubmit={(e) => { e.preventDefault(); setTouched(true); if (valid) create.mutate(); }}>
      <div className="space-y-4">
        <Card title="Patient" subtitle="Names and contacts in this demo are synthetic. Leave the name blank to have one generated.">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Field label="First name"><input className="input" value={id.first_name} onChange={(e) => set('first_name', e.target.value)} autoComplete="off" /></Field>
            <Field label="Last name"><input className="input" value={id.last_name} onChange={(e) => set('last_name', e.target.value)} autoComplete="off" /></Field>
            <Field label="Age (required)" error={show('age')}><input className="input num" type="number" min={0} max={120} value={id.age} aria-invalid={!!show('age')} onChange={(e) => set('age', e.target.value)} /></Field>
            <Field label="Gender (required)" error={show('gender')}><select className="input" value={id.gender} aria-invalid={!!show('gender')} onChange={(e) => set('gender', e.target.value)}><option value="">Choose...</option>{reference.genders.map((g) => <option key={g}>{g}</option>)}</select></Field>
            <Field label="Race"><select className="input" value={id.race} onChange={(e) => set('race', e.target.value)}><option value="">Not recorded</option>{reference.races.map((g) => <option key={g}>{g}</option>)}</select></Field>
            <Field label="Preferred language"><select className="input" value={id.preferred_language} onChange={(e) => set('preferred_language', e.target.value as Language)}>{reference.languages.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}</select></Field>
            <Field label="Phone"><input className="input" value={id.phone} onChange={(e) => set('phone', e.target.value)} autoComplete="off" /></Field>
            <Field label="Email" error={show('email')}><input className="input" type="email" value={id.email} aria-invalid={!!show('email')} onChange={(e) => set('email', e.target.value)} autoComplete="off" /></Field>
          </div>
          <div className="mt-3 flex flex-wrap gap-x-5 gap-y-2 text-[13px]">
            {([['lives_alone', 'Lives alone'], ['has_caregiver', 'Has a caregiver at home'], ['transport_barrier', 'Transport barrier']] as const).map(([k, l]) => (
              <label key={k} className="flex items-center gap-2"><input type="checkbox" className="accent-[var(--accent)]" checked={id[k]} onChange={(e) => set(k, e.target.checked)} />{l}</label>))}
            <span className="text-[12px] text-ink-3">Social screening guides intervention suggestions. It is not a model input.</span>
          </div>
        </Card>

        <Card title="Encounter">
          <div className="grid gap-3 sm:grid-cols-3">
            <div><span className="label">Status</span><Segmented label="Encounter status" value={status} onChange={setStatus} options={[{ value: 'inpatient', label: 'Inpatient' }, { value: 'discharged', label: 'Discharged' }]} /></div>
            <Field label="Department" hint="Derived from specialty and primary diagnosis when left on automatic."><select className="input" value={department} onChange={(e) => setDepartment(e.target.value)}><option value="">Automatic</option>{reference.departments.map((d) => <option key={d.name}>{d.name}</option>)}</select></Field>
            <Field label="Care coordinator"><select className="input" value={coordinator} onChange={(e) => setCoordinator(e.target.value)}><option value="">Unassigned</option>{reference.users.filter((u) => u.role === 'coordinator').map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></Field>
          </div>
        </Card>

        {[...GROUPS, ...(other.length ? [{ title: 'Other model inputs', keys: other.map((s) => s.key) }] : [])].map((g) => {
          const specs = g.keys.map((k) => specByKey.get(k)).filter((s): s is FeatureSpec => !!s);
          if (!specs.length) return null;
          return (
            <Card key={g.title} title={g.title}>
              <div className="grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-3">
                {specs.map((s) => (
                  <div key={s.key} className={cx(s.type === 'medications' && 'sm:col-span-2 lg:col-span-3')}>
                    {s.type === 'icd9' ? (
                      <Field label={s.label} hint={reference.common_diagnoses.find((c) => c.code === features[s.key])?.description ?? s.help} error={errors[s.key] ?? serverFields[`features.${s.key}`]}>
                        <input className="input" list="icd9-codes" placeholder="e.g. 428" value={(features[s.key] as string | null | undefined) ?? ''} aria-invalid={!!errors[s.key]} onChange={(e) => setFeatures((f) => ({ ...f, [s.key]: e.target.value.trim() || null }))} />
                      </Field>
                    ) : (
                      <div title={s.help}><FeatureControl spec={s} value={valueOf(s)} medNames={medNames} onChange={(v) => setFeatures((f) => ({ ...f, [s.key]: v }))} />
                        {serverFields[`features.${s.key}`] && <span className="mt-1 block text-[12px]" style={{ color: 'var(--tier-critical-ink)' }} role="alert">{serverFields[`features.${s.key}`]}</span>}</div>
                    )}
                  </div>
                ))}
              </div>
            </Card>
          );
        })}
        <datalist id="icd9-codes">{reference.common_diagnoses.map((c) => <option key={c.code} value={c.code}>{c.description} ({c.group})</option>)}</datalist>
      </div>

      <div className="space-y-4 xl:sticky xl:top-0">
        <Card title="Instant risk preview" subtitle="Scored live as you type. Nothing is saved until you add the patient."
          actions={preview.isFetching ? <LoaderCircle size={14} className="animate-spin text-ink-3" aria-label="Scoring" /> : undefined}>
          {debounced === null ? <p className="m-0 text-[13px] text-ink-3">Enter the age and gender to see a score.</p>
            : preview.isError && !preview.data ? <ErrorState error={preview.error} onRetry={() => void preview.refetch()} compact />
              : !preview.data ? <Skeleton style={{ height: 120 }} /> : (
                <div aria-live="polite">
                  <div className="flex items-end gap-3"><span className="display num text-[46px] font-semibold leading-none">{pct(preview.data.probability, 0)}</span><div className="pb-1"><TierBadge tier={preview.data.tier} /><div className="mt-1 text-[12px] text-ink-3 num">{preview.data.percentile.toFixed(0)}th percentile</div></div></div>
                  <div className="mt-3"><div className="eyebrow mb-1">Main drivers</div><DriverChips drivers={preview.data.drivers.filter((d) => d.direction === 'increases')} max={4} /></div>
                  {(preview.data.tier === 'high' || preview.data.tier === 'critical') && <Callout tone="warn" className="mt-3">This patient will enter the clinician review queue: high and critical flags need sign-off.</Callout>}
                </div>
              )}
        </Card>
        <Card>
          {touched && !valid && <Callout tone="critical" className="mb-3" title="Please fix these fields">{Object.values(errors).join(' ')}</Callout>}
          {Object.keys(serverFields).length > 0 && <Callout tone="critical" className="mb-3" title="The server rejected some values"><ul className="m-0 list-disc pl-4">{Object.entries(serverFields).map(([k, v]) => <li key={k}><b>{k}</b>: {v}</li>)}</ul></Callout>}
          <Button type="submit" variant="primary" className="w-full" loading={create.isPending} icon={<UserPlus size={15} aria-hidden />}>Add patient and score</Button>
          <p className="mt-2 text-[12px] text-ink-3">The patient is scored, the drivers are stored and a rules-based care plan is drafted for review.</p>
        </Card>
      </div>
    </form>
  );
}

function CsvUpload() {
  const toast = useToast();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [status, setStatus] = useState<EncounterStatus>('inpatient');
  const [drag, setDrag] = useState(false);
  const [result, setResult] = useState<CsvUploadResult | null>(null);
  const template = useMutation({ mutationFn: api.downloadTemplate, onError: (e) => toast.error('Could not download the template', e) });
  const upload = useMutation({
    mutationFn: () => api.uploadPatients(file!, status),
    onSuccess: (r) => { setResult(r); if (r.created > 0) toast.success(`${r.created} patients imported and scored`, r.failed ? `${r.failed} rows were skipped. See the validation report.` : undefined); else toast.error('No rows were imported', 'See the validation report.'); },
    onError: (e) => toast.error('Upload failed', e),
  });
  const choose = (f: File | undefined) => {
    if (!f) return;
    if (!/\.csv$/i.test(f.name)) return toast.error('Please choose a .csv file');
    setFile(f); setResult(null);
  };
  return (
    <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <Card title="Upload a CSV" subtitle="Up to 2,000 rows. Columns use the raw UCI dataset names, so any slice of diabetic_data.csv works unchanged."
        actions={<Button icon={<Download size={14} aria-hidden />} loading={template.isPending} onClick={() => template.mutate()}>Download template</Button>}>
        <div onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)} onDrop={(e) => { e.preventDefault(); setDrag(false); choose(e.dataTransfer.files[0]); }}
          className={cx('flex flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-10 text-center transition-colors', drag ? 'border-accent bg-accent-soft' : 'border-line-strong bg-surface-2')}>
          <Upload size={26} className="mb-2 text-ink-3" aria-hidden />
          <div className="text-[14px] font-semibold">{file ? file.name : 'Drop a CSV file here'}</div>
          <div className="mt-0.5 text-[12.5px] text-ink-3 num">{file ? `${(file.size / 1024).toFixed(1)} KB` : 'or choose one from your computer'}</div>
          <input ref={inputRef} type="file" accept=".csv,text/csv" className="sr-only" id="csv-file" onChange={(e) => { choose(e.target.files?.[0]); e.target.value = ''; }} />
          <label htmlFor="csv-file" className="btn btn-secondary btn-sm mt-3 cursor-pointer" tabIndex={0} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') inputRef.current?.click(); }}>{file ? 'Choose another file' : 'Choose file'}</label>
        </div>
        <div className="mt-4 flex flex-wrap items-end justify-between gap-3">
          <div><span className="label">Import these patients as</span><Segmented label="Imported encounter status" value={status} onChange={setStatus} options={[{ value: 'inpatient', label: 'Inpatients' }, { value: 'discharged', label: 'Discharged' }]} /></div>
          <Button variant="primary" disabled={!file} loading={upload.isPending} onClick={() => upload.mutate()} icon={<Upload size={14} aria-hidden />}>Validate and import</Button>
        </div>
        <ul className="mt-4 list-disc space-y-1 pl-5 text-[12.5px] text-ink-2">
          <li>A header row is required. Missing columns take the model's default values.</li>
          <li><code>age</code> may be a band such as <code>[70-80)</code> or a plain number.</li>
          <li>Optional identity columns: first_name, last_name, phone, email, preferred_language, department.</li>
          <li>Rows that fail validation are reported and skipped. Valid rows are still imported.</li>
        </ul>
      </Card>

      <Card title="Validation report" subtitle={result ? result.filename : 'Results appear here after an upload'}>
        {!result ? <div className="flex flex-col items-center py-12 text-center text-[13px] text-ink-3"><FileText size={26} className="mb-2" aria-hidden />No file has been processed yet.</div> : (
          <div className="space-y-4">
            <div className="grid grid-cols-3 gap-2 text-center">
              {[['Rows received', result.rows_received, undefined], ['Imported', result.created, 'var(--tier-low-bg)'], ['Skipped', result.failed, result.failed ? 'var(--tier-critical-bg)' : undefined]].map(([l, v, bg]) => (
                <div key={String(l)} className="rounded-xl px-3 py-2.5" style={{ background: (bg as string | undefined) ?? 'var(--surface-2)' }}><div className="display num text-[26px] font-semibold leading-none">{v}</div><div className="mt-1 text-[11.5px] text-ink-2">{l}</div></div>))}
            </div>
            {result.created > 0 && <div className="flex flex-wrap items-center gap-1.5"><span className="eyebrow mr-1">Risk tiers</span>{TIERS.map((t) => <span key={t} className="chip num"><span className="h-2 w-2 rounded-sm" style={{ background: tierColor(t) }} aria-hidden />{TIER_LABEL[t]} {result.tier_counts[t] ?? 0}</span>)}</div>}
            {result.errors.length > 0 && (
              <div><div className="eyebrow mb-1">Rows skipped</div>
                <div className="max-h-48 overflow-y-auto rounded-xl border border-line"><table className="table"><thead><tr><th className="w-20">Row</th><th>Problem</th></tr></thead><tbody>{result.errors.map((e, i) => <tr key={i}><td className="num">{e.row}</td><td>{e.message}</td></tr>)}</tbody></table></div></div>
            )}
            {result.preview.length > 0 && (
              <div><div className="eyebrow mb-1">Imported patients{result.created > result.preview.length ? ` (first ${result.preview.length})` : ''}</div>
                <div className="max-h-80 overflow-y-auto rounded-xl border border-line"><table className="table"><thead><tr><th>Patient</th><th>Department</th><th>Diagnosis</th><th>Risk</th></tr></thead><tbody>
                  {result.preview.map((p) => <tr key={p.encounter_id} className="row-hover"><td><Link to={`/encounters/${p.encounter_id}`} className="font-semibold hover:underline">{p.name}</Link><div className="text-[11.5px] text-ink-3">{p.age} {p.gender} · {p.mrn}</div></td><td>{p.department}</td><td>{p.primary_diagnosis}</td>
                    <td>{p.risk ? <TierBadge tier={p.risk.effective_tier} score={p.risk.risk_score} size="sm" /> : 'n/a'}</td></tr>)}
                </tbody></table></div>
                <Link to="/worklist" className="btn btn-secondary btn-sm mt-3">Open the worklist</Link></div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}

export default function Intake() {
  const [tab, setTab] = useState<'manual' | 'csv'>('manual');
  return (
    <div>
      <PageHeader eyebrow="Data ingestion" title="Patient intake" description="Add a patient by hand or import a batch. Each new encounter is scored immediately, its risk drivers are explained and a first care plan is drafted." />
      <div className="mb-4"><Tabs label="Intake method" value={tab} onChange={setTab} tabs={[{ value: 'manual', label: 'Manual entry' }, { value: 'csv', label: 'CSV upload' }]} /></div>
      {tab === 'manual' ? <ManualForm /> : <CsvUpload />}
    </div>
  );
}
