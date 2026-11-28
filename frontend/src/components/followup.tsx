import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Ban, Bell, Check, Clock, Mail, MessageCircle, Pencil, Phone, Play, Save, Send, Smartphone, UserCheck, Video, Home, Building2 } from 'lucide-react';
import type { FollowupTask, Language, Reminder, ReminderChannel, ReminderPurpose, TaskChannel, TaskOutcome } from '../types/api';
import { api } from '../lib/api';
import { LANGUAGE_NAMES, fmtDateTime, humanize, isoToLocalInput, localInputToISO, relTime } from '../lib/format';
import { useSession } from '../lib/session';
import { Avatar, Badge, Button, Callout, Field, Modal, ModeBadge, cx, useToast } from './ui';
import { TaskStatusBadge, TierBadge } from './risk';

/** After any write, every list that could show the changed entity is refreshed. */
export function useRefresh() {
  const qc = useQueryClient();
  return () => void qc.invalidateQueries();
}

const CHANNEL_ICON: Record<TaskChannel, typeof Phone> = { phone: Phone, in_person: Home, video: Video, internal: Building2, message: MessageCircle };
const REMINDER_ICON: Record<ReminderChannel, typeof Phone> = { sms: Smartphone, whatsapp: MessageCircle, email: Mail };

/* ---- Outcome logging ------------------------------------------------------------ */
export function OutcomeModal({ task, onClose }: { task: FollowupTask | null; onClose: () => void }) {
  const { reference } = useSession();
  const toast = useToast();
  const refresh = useRefresh();
  const [outcome, setOutcome] = useState<TaskOutcome | ''>('');
  const [notes, setNotes] = useState('');
  useEffect(() => { setOutcome(''); setNotes(''); }, [task?.id]);
  const save = useMutation({
    mutationFn: () => api.updateFollowup(task!.id, { status: 'completed', outcome: outcome as TaskOutcome, outcome_notes: notes.trim() || undefined }),
    onSuccess: (t) => {
      if (outcome === 'no_answer') toast.info(t.status === 'missed' ? 'Third attempt without answer: task marked missed' : `No answer logged (attempt ${t.attempts}). Task moved to ${fmtDateTime(t.due_at)}`);
      else if (outcome === 'escalated_to_clinician') toast.success('Outcome logged and escalated', 'A task was created for the attending clinician, due today.');
      else if (outcome === 'readmitted') toast.info('Readmission recorded', 'The encounter outcome was set to readmitted within 30 days.');
      else toast.success('Outcome logged');
      refresh();
      onClose();
    },
    onError: (e) => toast.error('Could not log the outcome', e),
  });
  const options = reference?.task_outcomes ?? [];
  return (
    <Modal open={task !== null} onClose={onClose} title="Log follow-up outcome" subtitle={task ? `${task.title} · ${task.patient_name}` : undefined}
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!outcome} loading={save.isPending} onClick={() => save.mutate()} icon={<Check size={14} aria-hidden />}>Save outcome</Button></>}>
      {task && (
        <div className="space-y-3">
          <fieldset className="m-0 border-0 p-0">
            <legend className="label">What happened? (required)</legend>
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {options.map((o) => (
                <label key={o.value} className={cx('flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-[13px]', outcome === o.value ? 'border-accent bg-accent-soft' : 'border-line hover:bg-surface-2')}>
                  <input type="radio" name="outcome" value={o.value} checked={outcome === o.value} onChange={() => setOutcome(o.value)} />{o.label}
                </label>
              ))}
            </div>
            {options.length === 0 && <p className="text-[12.5px] text-ink-3">Outcome options are unavailable because reference data did not load.</p>}
          </fieldset>
          {outcome === 'no_answer' && <Callout>The task stays open, the attempt count goes up and it moves one day. After three attempts it is marked missed.</Callout>}
          {outcome === 'readmitted' && <Callout tone="warn">This also records the encounter outcome as readmitted within 30 days and cancels the remaining tasks.</Callout>}
          {outcome === 'escalated_to_clinician' && <Callout>A task is created for the attending clinician, due today.</Callout>}
          <Field label="Notes" hint="What the patient reported, what was agreed, next step.">
            <textarea className="input" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} />
          </Field>
        </div>
      )}
    </Modal>
  );
}

/* ---- New task --------------------------------------------------------------------- */
export function NewTaskModal({ encounterId, patientName, open, onClose }: { encounterId: number; patientName: string; open: boolean; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const { reference } = useSession();
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [channel, setChannel] = useState<TaskChannel>('phone');
  const [due, setDue] = useState(isoToLocalInput(null));
  const [assignee, setAssignee] = useState('');
  useEffect(() => { if (open) { setTitle(''); setDescription(''); setDue(isoToLocalInput(new Date(Date.now() + 864e5).toISOString())); } }, [open]);
  const create = useMutation({
    mutationFn: () => api.createFollowup({ encounter_id: encounterId, title: title.trim(), description: description.trim() || undefined, channel, due_at: localInputToISO(due), assigned_to: assignee ? Number(assignee) : null }),
    onSuccess: () => { toast.success('Follow-up task created'); refresh(); onClose(); },
    onError: (e) => toast.error('Could not create the task', e),
  });
  return (
    <Modal open={open} onClose={onClose} title="New follow-up task" subtitle={patientName}
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!title.trim() || !due} loading={create.isPending} onClick={() => create.mutate()}>Create task</Button></>}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Title" className="sm:col-span-2"><input className="input" data-autofocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder="For example: confirm glucose log by phone" /></Field>
        <Field label="Details" className="sm:col-span-2"><textarea className="input" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
        <Field label="Channel"><select className="input" value={channel} onChange={(e) => setChannel(e.target.value as TaskChannel)}>{(['phone', 'in_person', 'video', 'message', 'internal'] as TaskChannel[]).map((c) => <option key={c} value={c}>{humanize(c)}</option>)}</select></Field>
        <Field label="Due"><input type="datetime-local" className="input" value={due} onChange={(e) => setDue(e.target.value)} /></Field>
        <Field label="Assign to" className="sm:col-span-2"><select className="input" value={assignee} onChange={(e) => setAssignee(e.target.value)}><option value="">Unassigned</option>{(reference?.users ?? []).filter((u) => u.role !== 'admin').map((u) => <option key={u.id} value={u.id}>{u.name} ({humanize(u.role)})</option>)}</select></Field>
      </div>
    </Modal>
  );
}

/* ---- Task card ---------------------------------------------------------------------- */
export function TaskCard({ task, showPatient = true, onOutcome, onRemind }: { task: FollowupTask; showPatient?: boolean; onOutcome: (t: FollowupTask) => void; onRemind: (t: FollowupTask) => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const { reference } = useSession();
  const [reassign, setReassign] = useState(false);
  const patch = useMutation({
    mutationFn: (body: Parameters<typeof api.updateFollowup>[1]) => api.updateFollowup(task.id, body),
    onSuccess: () => { refresh(); setReassign(false); },
    onError: (e) => toast.error('Could not update the task', e),
  });
  const open = task.status === 'pending' || task.status === 'in_progress';
  const Icon = CHANNEL_ICON[task.channel] ?? Phone;
  return (
    <article className="rounded-xl border bg-surface p-3 text-[13px] anim-rise" style={{ borderColor: task.is_overdue ? 'color-mix(in srgb, var(--tier-critical) 55%, var(--line))' : 'var(--line)' }}>
      <div className="flex items-start gap-2">
        <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-ink-2" title={humanize(task.channel)}><Icon size={14} aria-label={humanize(task.channel)} /></span>
        <div className="min-w-0 flex-1">
          <div className="font-semibold leading-snug">{task.title}</div>
          {showPatient && <Link to={`/encounters/${task.encounter_id}`} className="text-[12.5px] text-ink-2 hover:underline">{task.patient_name} · {task.mrn}</Link>}
        </div>
        {showPatient && <TierBadge tier={task.effective_tier} size="sm" />}
      </div>
      {task.description && <p className="mt-1.5 line-clamp-2 text-[12.5px] text-ink-2">{task.description}</p>}
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <TaskStatusBadge status={task.status} overdue={task.is_overdue} />
        <span className="chip num" title={fmtDateTime(task.due_at)}><Clock size={10} aria-hidden />{open ? (task.is_overdue ? `${task.days_overdue} d overdue` : `Due ${relTime(task.due_at)}`) : fmtDateTime(task.completed_at ?? task.due_at)}</span>
        {task.attempts > 0 && <span className="chip num">{task.attempts} attempt{task.attempts === 1 ? '' : 's'}</span>}
        {task.outcome && <Badge tone={task.outcome === 'readmitted' || task.outcome === 'escalated_to_clinician' ? 'serious' : 'good'}>{humanize(task.outcome)}</Badge>}
        <span className="ml-auto inline-flex items-center gap-1 text-[11.5px] text-ink-3"><Avatar user={task.assigned_to} size={20} />{task.assigned_to?.name ?? humanize(task.owner_role)}</span>
      </div>
      {task.outcome_notes && <p className="mt-1.5 rounded-lg bg-surface-2 px-2.5 py-1.5 text-[12px] text-ink-2">{task.outcome_notes}</p>}
      {showPatient && open && task.channel === 'phone' && <div className="mt-1.5 text-[12px] text-ink-3 num"><Phone size={10} className="inline" aria-hidden /> {task.phone} (synthetic)</div>}
      {open && (
        <div className="mt-2.5 flex flex-wrap gap-1.5 border-t border-line pt-2.5">
          {task.status === 'pending' && <Button size="sm" icon={<Play size={12} aria-hidden />} loading={patch.isPending} onClick={() => patch.mutate({ status: 'in_progress' })}>Start</Button>}
          <Button size="sm" variant="primary" icon={<Check size={12} aria-hidden />} onClick={() => onOutcome(task)}>Log outcome</Button>
          <Button size="sm" icon={<Bell size={12} aria-hidden />} onClick={() => onRemind(task)}>Reminder</Button>
          <Button size="sm" variant="ghost" icon={<UserCheck size={12} aria-hidden />} onClick={() => setReassign((v) => !v)} aria-expanded={reassign}>Reassign</Button>
          <Button size="sm" variant="ghost" icon={<Ban size={12} aria-hidden />} onClick={() => patch.mutate({ status: 'cancelled' })}>Cancel</Button>
          {reassign && (
            <select className="input mt-1" aria-label="Reassign task to" defaultValue={task.assigned_to?.id ?? ''} onChange={(e) => patch.mutate({ assigned_to: e.target.value ? Number(e.target.value) : null })}>
              <option value="">Unassigned</option>
              {(reference?.users ?? []).filter((u) => u.role !== 'admin').map((u) => <option key={u.id} value={u.id}>{u.name} ({humanize(u.role)})</option>)}
            </select>
          )}
        </div>
      )}
    </article>
  );
}

/* ---- Reminder composer: generate -> edit -> simulated send ------------------------------ */
export function ReminderComposer({ open, onClose, encounterId, patientName, task, defaultLanguage }: {
  open: boolean; onClose: () => void; encounterId: number; patientName: string; task?: FollowupTask | null; defaultLanguage?: Language;
}) {
  const { reference } = useSession();
  const toast = useToast();
  const refresh = useRefresh();
  const [channel, setChannel] = useState<ReminderChannel>('sms');
  const [purpose, setPurpose] = useState<ReminderPurpose>('followup_call_notice');
  const [language, setLanguage] = useState<Language | ''>(defaultLanguage ?? '');
  const [draft, setDraft] = useState<Reminder | null>(null);
  const [body, setBody] = useState('');
  const [subject, setSubject] = useState('');
  useEffect(() => { if (open) { setDraft(null); setLanguage(defaultLanguage ?? ''); setPurpose(task ? (task.channel === 'phone' ? 'followup_call_notice' : 'appointment_reminder') : 'wellness_check'); } }, [open, task, defaultLanguage]);

  const generate = useMutation({
    mutationFn: () => api.generateReminder({ encounter_id: encounterId, channel, purpose, language: language || undefined, task_id: task?.id ?? null }),
    onSuccess: (r) => { setDraft(r); setBody(r.body); setSubject(r.subject ?? ''); refresh(); },
    onError: (e) => toast.error('Could not draft the reminder', e),
  });
  const dirty = draft !== null && (body !== draft.body || subject !== (draft.subject ?? ''));
  const save = useMutation({
    mutationFn: () => api.updateReminder(draft!.id, { body, subject: draft!.channel === 'email' ? subject : undefined }),
    onSuccess: (r) => { setDraft(r); toast.success('Draft saved'); refresh(); },
    onError: (e) => toast.error('Could not save the draft', e),
  });
  const send = useMutation({
    mutationFn: async () => { if (dirty) await api.updateReminder(draft!.id, { body, subject: draft!.channel === 'email' ? subject : undefined }); return api.sendReminder(draft!.id); },
    onSuccess: (r) => { toast.success('Reminder sent (simulated)', `${humanize(r.channel)} to ${r.recipient}. Provider id ${r.provider_message_id ?? 'n/a'}. Nothing left this machine.`); refresh(); onClose(); },
    onError: (e) => toast.error('Could not send the reminder', e),
  });
  const limit = channel === 'sms' ? 320 : channel === 'whatsapp' ? 700 : null;

  return (
    <Modal open={open} onClose={onClose} width={620} title="Draft a reminder" subtitle={`${patientName}${task ? ` · ${task.title}` : ''}`}
      footer={draft ? (
        <><Button variant="ghost" onClick={() => setDraft(null)}>Back</Button><Button disabled={!dirty} loading={save.isPending} icon={<Save size={13} aria-hidden />} onClick={() => save.mutate()}>Save draft</Button>
          <Button variant="primary" loading={send.isPending} disabled={!body.trim()} icon={<Send size={13} aria-hidden />} onClick={() => send.mutate()}>Send (simulated)</Button></>
      ) : (<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" loading={generate.isPending} onClick={() => generate.mutate()}>Generate draft</Button></>)}>
      {!draft ? (
        <div className="space-y-3">
          <fieldset className="m-0 border-0 p-0"><legend className="label">Channel</legend>
            <div className="grid grid-cols-3 gap-2">
              {(['sms', 'whatsapp', 'email'] as ReminderChannel[]).map((c) => { const I = REMINDER_ICON[c]; return (
                <label key={c} className={cx('flex cursor-pointer items-center justify-center gap-2 rounded-lg border px-3 py-2.5 text-[13px] font-semibold', channel === c ? 'border-accent bg-accent-soft text-accent-text' : 'border-line hover:bg-surface-2')}>
                  <input type="radio" className="sr-only" name="channel" checked={channel === c} onChange={() => setChannel(c)} /><I size={15} aria-hidden />{c === 'sms' ? 'SMS' : humanize(c)}
                </label>); })}
            </div>
          </fieldset>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Purpose"><select className="input" value={purpose} onChange={(e) => setPurpose(e.target.value as ReminderPurpose)}>
              {(reference?.reminder_purposes ?? []).map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}</select></Field>
            <Field label="Language" hint="Defaults to the patient's preferred language."><select className="input" value={language} onChange={(e) => setLanguage(e.target.value as Language | '')}>
              <option value="">Patient's preferred language</option>{(reference?.languages ?? []).map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}</select></Field>
          </div>
          {purpose === 'discharge_instructions' && <Callout tone="warn">Discharge instructions can be sent only when a clinician has approved a discharge summary in this language.</Callout>}
          <Callout>Messages never contain diagnoses or risk levels, because phones are often shared. Sending is simulated and logged; nothing leaves this machine.</Callout>
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge icon={<Pencil size={10} aria-hidden />} tone="warn">Draft</Badge><ModeBadge mode={draft.mode} model={draft.model} />
            <span className="chip">{humanize(draft.purpose)}</span><span className="chip">{LANGUAGE_NAMES[draft.language]}</span><span className="chip num">To {draft.recipient} (synthetic)</span>
          </div>
          {draft.channel === 'email' && <Field label="Subject"><input className="input" value={subject} onChange={(e) => setSubject(e.target.value)} /></Field>}
          <Field label="Message" hint={limit ? `${body.length} of ${limit} characters` : `${body.length} characters`} error={limit && body.length > limit ? `Over the ${limit}-character limit for this channel (${body.length})` : undefined}>
            <textarea className="input" rows={draft.channel === 'email' ? 10 : 6} value={body} onChange={(e) => setBody(e.target.value)} lang={draft.language} data-autofocus />
          </Field>
        </div>
      )}
    </Modal>
  );
}

/* ---- Reminder card (message log) ------------------------------------------------------------ */
export function ReminderCard({ reminder, showPatient }: { reminder: Reminder; showPatient?: boolean }) {
  const toast = useToast();
  const refresh = useRefresh();
  const [editing, setEditing] = useState(false);
  const [body, setBody] = useState(reminder.body);
  const [when, setWhen] = useState('');
  useEffect(() => setBody(reminder.body), [reminder.body]);
  const Icon = REMINDER_ICON[reminder.channel];
  const editable = reminder.status === 'draft' || reminder.status === 'scheduled';
  const send = useMutation({ mutationFn: () => api.sendReminder(reminder.id), onSuccess: (r) => { toast.success('Reminder sent (simulated)', `Provider id ${r.provider_message_id ?? 'n/a'}`); refresh(); }, onError: (e) => toast.error('Could not send', e) });
  const patch = useMutation({ mutationFn: (b: Parameters<typeof api.updateReminder>[1]) => api.updateReminder(reminder.id, b), onSuccess: () => { setEditing(false); refresh(); }, onError: (e) => toast.error('Could not update the reminder', e) });
  const tone = reminder.status === 'sent' ? 'good' : reminder.status === 'draft' ? 'warn' : reminder.status === 'scheduled' ? 'info' : reminder.status === 'failed' ? 'critical' : 'neutral';
  return (
    <article className="rounded-xl border border-line bg-surface p-3 text-[13px]">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-surface-2 text-ink-2"><Icon size={14} aria-label={reminder.channel} /></span>
        <span className="font-semibold">{humanize(reminder.purpose)}</span>
        <Badge tone={tone}>{reminder.status === 'sent' ? 'Sent (simulated)' : humanize(reminder.status)}</Badge>
        <span className="chip">{LANGUAGE_NAMES[reminder.language]}</span>
        <ModeBadge mode={reminder.mode} model={reminder.model} compact />
        {reminder.auto_generated && <span className="chip">Auto-drafted</span>}
      </div>
      <div className="mt-1 text-[12px] text-ink-3 num">
        {showPatient && <><Link className="font-semibold text-ink-2 hover:underline" to={`/encounters/${reminder.encounter_id}`}>{reminder.patient_name}</Link> · </>}
        To {reminder.recipient}{reminder.task_title ? ` · for "${reminder.task_title}"` : ''}
      </div>
      {editing ? (
        <textarea className="input mt-2" rows={5} value={body} onChange={(e) => setBody(e.target.value)} aria-label="Reminder message" lang={reminder.language} />
      ) : (
        <div className="mt-2 whitespace-pre-wrap rounded-xl rounded-tl-sm bg-surface-2 px-3 py-2 text-[13px] leading-relaxed" lang={reminder.language}>
          {reminder.subject && <div className="mb-1 font-semibold">{reminder.subject}</div>}{reminder.body}
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11.5px] text-ink-3">
        {reminder.status === 'sent' ? <span className="num">Sent {fmtDateTime(reminder.sent_at)} by {reminder.sent_by?.name ?? 'n/a'} · {humanize(reminder.delivery_status)} · {reminder.provider_message_id}</span>
          : reminder.status === 'scheduled' ? <span className="num">Scheduled for {fmtDateTime(reminder.scheduled_for)}</span> : <span className="num">Drafted {relTime(reminder.created_at)}{reminder.created_by ? ` by ${reminder.created_by.name}` : ' by the system'}</span>}
        {editable && (
          <span className="ml-auto flex flex-wrap items-center gap-1.5">
            {editing ? (
              <><Button size="sm" variant="ghost" onClick={() => { setEditing(false); setBody(reminder.body); }}>Discard</Button><Button size="sm" loading={patch.isPending} onClick={() => patch.mutate({ body })}>Save</Button></>
            ) : (
              <>
                <input type="datetime-local" className="input !w-auto !py-1 text-[12px]" aria-label="Schedule send time" value={when} onChange={(e) => setWhen(e.target.value)} />
                <Button size="sm" disabled={!when} onClick={() => patch.mutate({ scheduled_for: localInputToISO(when) })}>Schedule</Button>
                <Button size="sm" variant="ghost" icon={<Pencil size={12} aria-hidden />} onClick={() => setEditing(true)}>Edit</Button>
                <Button size="sm" variant="ghost" onClick={() => patch.mutate({ status: 'cancelled' })}>Cancel</Button>
                <Button size="sm" variant="primary" loading={send.isPending} icon={<Send size={12} aria-hidden />} onClick={() => send.mutate()}>Send (simulated)</Button>
              </>
            )}
          </span>
        )}
      </div>
    </article>
  );
}
