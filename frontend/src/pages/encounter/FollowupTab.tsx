import { useState } from 'react';
import { Bell, ListChecks, Plus } from 'lucide-react';
import type { EncounterDetail, FollowupTask } from '../../types/api';
import { Button, Card, EmptyState } from '../../components/ui';
import { NewTaskModal, OutcomeModal, ReminderCard, ReminderComposer, TaskCard } from '../../components/followup';

export function FollowupTab({ d }: { d: EncounterDetail }) {
  const [outcomeFor, setOutcomeFor] = useState<FollowupTask | null>(null);
  const [composer, setComposer] = useState<{ task: FollowupTask | null } | null>(null);
  const [newTask, setNewTask] = useState(false);
  const open = d.tasks.filter((t) => t.status === 'pending' || t.status === 'in_progress').sort((a, b) => a.due_at.localeCompare(b.due_at));
  const closed = d.tasks.filter((t) => !(t.status === 'pending' || t.status === 'in_progress')).sort((a, b) => (b.completed_at ?? b.updated_at).localeCompare(a.completed_at ?? a.updated_at));
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <Card title="Follow-up tasks" subtitle={`${open.length} open, ${closed.length} closed. Tasks are created when a clinician approves a plan.`}
        actions={<Button icon={<Plus size={14} aria-hidden />} onClick={() => setNewTask(true)}>New task</Button>}>
        {d.tasks.length === 0 ? (
          <EmptyState icon={<ListChecks size={22} aria-hidden />} title="No follow-up tasks yet" body={d.active_plan_id === null ? 'Tasks appear once the care plan is approved. You can also add one by hand.' : 'Add a task for anything the plan does not cover.'} />
        ) : (
          <div className="space-y-4">
            {open.length > 0 && <div className="space-y-2"><div className="eyebrow">Open</div>{open.map((t) => <TaskCard key={t.id} task={t} showPatient={false} onOutcome={setOutcomeFor} onRemind={(task) => setComposer({ task })} />)}</div>}
            {closed.length > 0 && <div className="space-y-2"><div className="eyebrow">Closed</div>{closed.map((t) => <TaskCard key={t.id} task={t} showPatient={false} onOutcome={setOutcomeFor} onRemind={(task) => setComposer({ task })} />)}</div>}
          </div>
        )}
      </Card>
      <Card title="Reminder messages" subtitle="SMS, WhatsApp and email drafts in the patient's language. Sending is simulated and logged."
        actions={<Button icon={<Bell size={14} aria-hidden />} onClick={() => setComposer({ task: null })}>Draft reminder</Button>}>
        {d.reminders.length === 0 ? <EmptyState icon={<Bell size={22} aria-hidden />} title="No reminders yet" body="Draft one here, or let the AI care team propose a set with its follow-up schedule." /> : (
          <div className="space-y-2">{d.reminders.map((r) => <ReminderCard key={r.id} reminder={r} />)}</div>
        )}
      </Card>
      <OutcomeModal task={outcomeFor} onClose={() => setOutcomeFor(null)} />
      <NewTaskModal open={newTask} onClose={() => setNewTask(false)} encounterId={d.encounter.id} patientName={d.patient.name} />
      <ReminderComposer open={composer !== null} onClose={() => setComposer(null)} encounterId={d.encounter.id} patientName={d.patient.name} task={composer?.task} defaultLanguage={d.patient.preferred_language} />
    </div>
  );
}
