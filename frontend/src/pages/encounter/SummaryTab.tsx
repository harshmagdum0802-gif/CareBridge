import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { ClipboardCheck, Download, FileText, Pencil, Printer, Save, Sparkles } from 'lucide-react';
import type { DischargeSummary, EncounterDetail, Language, ReadingLevel, SummaryMedication, SummarySection } from '../../types/api';
import { api } from '../../lib/api';
import { LANGUAGE_NAMES, fmtDateTime } from '../../lib/format';
import { useSession } from '../../lib/session';
import { Button, Callout, Card, EmptyState, Field, Segmented, cx, useToast } from '../../components/ui';
import { SummaryDocument } from '../../components/PlanView';
import { CitationList } from '../../components/Markdown';
import { useRefresh } from '../../components/followup';

/** Editor for the patient document: used here (PATCH while draft) and in review (modify). */
export function SummaryEditor({ summary, onChange }: { summary: DischargeSummary; onChange: (v: { title: string; greeting: string; sections: SummarySection[]; medications: SummaryMedication[] }) => void }) {
  const c = summary.content;
  const [title, setTitle] = useState(c.title);
  const [greeting, setGreeting] = useState(c.greeting);
  const [sections, setSections] = useState<SummarySection[]>(c.sections);
  const [medications, setMedications] = useState<SummaryMedication[]>(c.medications);
  // Reset only when a different summary is opened, so a background refetch never discards typing.
  useEffect(() => { setTitle(c.title); setGreeting(c.greeting); setSections(c.sections); setMedications(c.medications); /* eslint-disable-next-line */ }, [summary.id]);
  useEffect(() => { onChange({ title, greeting, sections, medications }); /* eslint-disable-next-line */ }, [title, greeting, sections, medications]);
  const setSec = (i: number, patch: Partial<SummarySection>) => setSections((s) => s.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  return (
    <div className="space-y-3" lang={c.language}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Title"><input className="input" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
        <Field label="Greeting"><input className="input" value={greeting} onChange={(e) => setGreeting(e.target.value)} /></Field>
      </div>
      {sections.map((s, i) => (
        <fieldset key={s.key} className="m-0 rounded-xl border border-line p-3">
          <legend className="px-1 text-[12px] font-semibold text-ink-2">{s.heading}</legend>
          <div className="grid gap-2">
            <Field label="Heading"><input className="input" value={s.heading} onChange={(e) => setSec(i, { heading: e.target.value })} /></Field>
            <Field label="Paragraph"><textarea className="input" rows={2} value={s.body} onChange={(e) => setSec(i, { body: e.target.value })} /></Field>
            <Field label="Bullet points" hint="One per line."><textarea className="input" rows={Math.max(2, s.items.length)} value={s.items.join('\n')} onChange={(e) => setSec(i, { items: e.target.value.split('\n').map((x) => x.trimStart()).filter((x, k, a) => x || k === a.length - 1) })} /></Field>
          </div>
        </fieldset>
      ))}
      {medications.length > 0 && (
        <fieldset className="m-0 rounded-xl border border-line p-3">
          <legend className="px-1 text-[12px] font-semibold text-ink-2">Medication instructions (never include a dose)</legend>
          <div className="grid gap-2">{medications.map((m, i) => (
            <Field key={m.name} label={m.name}><textarea className="input" rows={2} value={m.instruction} onChange={(e) => setMedications((x) => x.map((y, j) => (j === i ? { ...y, instruction: e.target.value } : y)))} /></Field>))}</div>
        </fieldset>
      )}
    </div>
  );
}

export function SummaryTab({ d }: { d: EncounterDetail }) {
  const { reference, canReview } = useSession();
  const toast = useToast();
  const refresh = useRefresh();
  const summaries = d.discharge_summaries;
  const [language, setLanguage] = useState<Language>(d.patient.preferred_language);
  const [level, setLevel] = useState<ReadingLevel>('simple');
  const [selected, setSelected] = useState<number | null>(summaries.find((s) => s.language === d.patient.preferred_language)?.id ?? summaries[0]?.id ?? null);
  const [editing, setEditing] = useState(false);
  const [edits, setEdits] = useState<Parameters<typeof api.updateSummary>[1]>({});
  const current = summaries.find((s) => s.id === selected) ?? summaries[0] ?? null;
  useEffect(() => setEditing(false), [current?.id]);

  const generate = useMutation({
    mutationFn: () => api.generateSummary(d.encounter.id, { language, reading_level: level }),
    onSuccess: (s) => { setSelected(s.id); toast.success(`${LANGUAGE_NAMES[s.language]} summary drafted`, s.content.mode === 'live' ? 'Written by the live LLM. A clinician must approve it.' : 'Composed by the offline engine. A clinician must approve it.'); refresh(); },
    onError: (e) => toast.error('Could not generate the summary', e),
  });
  const save = useMutation({ mutationFn: () => api.updateSummary(current!.id, edits), onSuccess: () => { toast.success('Edits saved to the draft'); setEditing(false); refresh(); }, onError: (e) => toast.error('Could not save the edits', e) });
  const exportText = useMutation({ mutationFn: () => api.downloadSummaryText(current!.id), onError: (e) => toast.error('Download failed', e) });
  const langs = reference?.languages ?? (Object.entries(LANGUAGE_NAMES).map(([value, label]) => ({ value: value as Language, label })));

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,8fr)_minmax(0,4fr)]">
      <div className="space-y-4">
        <Card title="Generate patient instructions" subtitle="Plain-language going-home plan in the patient's language, grounded in the discharge protocols">
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Language" className="w-[200px]"><select className="input" value={language} onChange={(e) => setLanguage(e.target.value as Language)}>
              {langs.map((l) => <option key={l.value} value={l.value}>{l.label}{l.value === d.patient.preferred_language ? ' (preferred)' : ''}</option>)}</select></Field>
            <div><span className="label">Reading level</span><Segmented label="Reading level" value={level} onChange={setLevel} options={[{ value: 'simple', label: 'Simple' }, { value: 'standard', label: 'Standard' }]} /></div>
            <Button variant="primary" icon={<Sparkles size={14} aria-hidden />} loading={generate.isPending} onClick={() => generate.mutate()}>Generate draft</Button>
          </div>
          {summaries.length > 0 && (
            <div className="mt-4 flex flex-wrap gap-1.5" role="tablist" aria-label="Summaries by language">
              {summaries.map((s) => (
                <button key={s.id} type="button" role="tab" aria-selected={s.id === current?.id} onClick={() => setSelected(s.id)} className={cx('chip cursor-pointer', s.id === current?.id && '!border-accent !bg-accent-soft !text-accent-text')}>
                  {LANGUAGE_NAMES[s.language]} · v{s.version} · {s.status}</button>
              ))}
            </div>
          )}
        </Card>

        {!current ? (
          <Card><EmptyState icon={<FileText size={22} aria-hidden />} title="No discharge summary yet" body="Generate one above, or run the AI care team, which drafts the summary as part of its plan." /></Card>
        ) : (
          <Card title={editing ? 'Edit the draft' : 'Patient document'} subtitle={`Version ${current.version} · drafted ${fmtDateTime(current.created_at)}${current.created_by ? ` by ${current.created_by.name}` : ''}`}
            actions={editing ? (
              <><Button variant="ghost" onClick={() => setEditing(false)}>Discard</Button><Button variant="primary" icon={<Save size={13} aria-hidden />} loading={save.isPending} onClick={() => save.mutate()}>Save edits</Button></>
            ) : (
              <>
                {current.status === 'draft' && <Button icon={<Pencil size={13} aria-hidden />} onClick={() => setEditing(true)}>Edit</Button>}
                <Button icon={<Download size={13} aria-hidden />} disabled={current.status !== 'approved'} loading={exportText.isPending} onClick={() => exportText.mutate()} title={current.status !== 'approved' ? 'Only approved summaries can be exported' : undefined}>Text file</Button>
                <Button icon={<Printer size={13} aria-hidden />} disabled={current.status !== 'approved'} onClick={() => window.print()} title={current.status !== 'approved' ? 'Only approved summaries can be printed for the patient' : undefined}>Print</Button>
              </>
            )}>
            {current.status === 'draft' && !editing && (
              <div className="mb-3 flex flex-wrap items-center gap-2 rounded-xl px-3.5 py-2.5 text-[13px]" style={{ background: 'var(--tier-moderate-bg)', color: 'var(--tier-moderate-ink)' }}>
                This draft cannot be printed or sent until a clinician approves it.
                {canReview(d.risk?.effective_tier ?? 'low', 'discharge_summary') ? <Link to={`/review?encounter=${d.encounter.id}`} className="btn btn-primary btn-sm ml-auto"><ClipboardCheck size={13} aria-hidden /> Review and approve</Link> : <span className="ml-auto text-[12px] font-semibold">Clinician sign-off required</span>}
              </div>
            )}
            {current.reviewed_by && <Callout className="mb-3" tone={current.status === 'rejected' ? 'critical' : 'good'} title={`${current.status === 'rejected' ? 'Rejected' : 'Approved'} by ${current.reviewed_by.name}, ${fmtDateTime(current.reviewed_at)}`}>{current.review_notes || 'No notes recorded.'}</Callout>}
            {editing ? <SummaryEditor summary={current} onChange={setEdits} /> : <SummaryDocument summary={current} className={current.status === 'approved' ? 'print-area' : undefined} />}
          </Card>
        )}
      </div>

      {current && (
        <div className="space-y-4">
          <Card title="For the clinician" subtitle="English clinical summary, not shown to the patient"><p className="m-0 text-[13.5px] leading-relaxed text-ink-2">{current.content.clinician_summary}</p></Card>
          {current.content.warning_signs.length > 0 && (
            <Card title="Warning signs taught" subtitle="Condition-specific, from the patient's diagnoses and medications">
              <ul className="m-0 list-disc space-y-1 pl-5 text-[13px]" lang={current.content.language}>{current.content.warning_signs.map((w, i) => <li key={i}>{w}</li>)}</ul>
            </Card>
          )}
          <Card title="Sources"><CitationList citations={current.content.citations} title="Protocols behind this document" />{current.content.citations.length === 0 && <p className="m-0 text-[13px] text-ink-3">No passages were cited.</p>}</Card>
        </div>
      )}
    </div>
  );
}
