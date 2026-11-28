import { useState } from 'react';
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query';
import { Bell, Mail, MessageCircle, Search, Smartphone } from 'lucide-react';
import type { Language, ReminderChannel } from '../types/api';
import { api } from '../lib/api';
import { LANGUAGE_NAMES } from '../lib/format';
import { useSession } from '../lib/session';
import { Button, Callout, Card, EmptyState, ErrorState, PageHeader, Pagination, QueryView, Select, Skeleton, SkeletonRows, Tabs, cx, useDebounced, useToast } from '../components/ui';
import { KpiTile } from '../components/charts';
import { ReminderCard, useRefresh } from '../components/followup';

type StatusTab = 'draft' | 'scheduled' | 'sent' | 'all';

export default function Reminders() {
  const { reference } = useSession();
  const toast = useToast();
  const refresh = useRefresh();
  const [tab, setTab] = useState<StatusTab>('draft');
  const [channel, setChannel] = useState<ReminderChannel | ''>('');
  const [language, setLanguage] = useState<Language | ''>('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [windowH, setWindowH] = useState('48');
  const q = useDebounced(search.trim());
  const params = { status: tab === 'all' ? undefined : tab, channel, language, q, page, page_size: 12 };
  const list = useQuery({ queryKey: ['reminders', params], queryFn: () => api.reminders(params), placeholderData: keepPreviousData });
  const stats = useQuery({ queryKey: ['reminder-stats'], queryFn: api.reminderStats });
  const runDue = useMutation({
    mutationFn: () => api.runDueReminders(Number(windowH)),
    onSuccess: (r) => { toast.success(`${r.generated} draft${r.generated === 1 ? '' : 's'} created`, `${r.skipped} tasks skipped because a reminder already exists.`); setTab('draft'); setPage(1); refresh(); },
    onError: (e) => toast.error('Could not draft reminders', e),
  });
  const reset = (fn: () => void) => { fn(); setPage(1); };
  const s = stats.data;

  return (
    <div>
      <PageHeader eyebrow="Patient messaging" title="Reminder centre" description="Automated follow-up reminder drafts in the patient's language. The system only drafts; a person reviews and sends. Delivery is simulated and logged."
        actions={<>
          <Select label="Look-ahead window" className="!w-[150px]" value={windowH} onChange={(v) => setWindowH(v || '48')} options={[{ value: '24', label: 'Next 24 hours' }, { value: '48', label: 'Next 48 hours' }, { value: '72', label: 'Next 72 hours' }, { value: '168', label: 'Next 7 days' }]} />
          <Button variant="primary" icon={<Bell size={14} aria-hidden />} loading={runDue.isPending} onClick={() => runDue.mutate()}>Generate due reminders</Button></>} />
      <Callout className="mb-4">Simulated provider: no SMS, WhatsApp message or email ever leaves this machine. Messages carry the patient's first name, the hospital name and a callback number, and never a diagnosis or risk level.</Callout>

      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        {!s ? (stats.isError ? <div className="col-span-full"><QueryView query={stats} compact>{() => null}</QueryView></div> : Array.from({ length: 4 }, (_, i) => <Skeleton key={i} style={{ height: 96 }} />)) : (
          <>
            <KpiTile label="Drafts to review" value={s.drafts} onClick={() => reset(() => setTab('draft'))} sub="Waiting for a person to send" />
            <KpiTile label="Scheduled" value={s.scheduled} onClick={() => reset(() => setTab('scheduled'))} sub="Send time set" />
            <KpiTile label="Sent, last 7 days" value={s.sent_7d} sub={`${s.sent_total} in total (simulated)`} onClick={() => reset(() => setTab('sent'))} />
            <div className="card px-4 py-3.5 text-[12.5px]">
              <div className="mb-1.5 text-[12px] font-semibold text-ink-2">By channel and language</div>
              <div className="flex flex-wrap gap-1.5">
                <span className="chip num"><Smartphone size={10} aria-hidden /> SMS {s.by_channel.sms ?? 0}</span><span className="chip num"><MessageCircle size={10} aria-hidden /> WhatsApp {s.by_channel.whatsapp ?? 0}</span><span className="chip num"><Mail size={10} aria-hidden /> Email {s.by_channel.email ?? 0}</span>
                {(Object.entries(s.by_language) as [Language, number][]).filter(([, n]) => n > 0).map(([l, n]) => <span key={l} className="chip num">{LANGUAGE_NAMES[l] ?? l} {n}</span>)}
              </div>
            </div>
          </>
        )}
      </div>

      <Card flush>
        <div className="px-4 pt-2"><Tabs label="Reminder status" value={tab} onChange={(v) => reset(() => setTab(v))} tabs={[{ value: 'draft', label: 'Drafts', count: s?.drafts }, { value: 'scheduled', label: 'Scheduled', count: s?.scheduled }, { value: 'sent', label: 'Message log' }, { value: 'all', label: 'All' }]} /></div>
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
          <div className="relative min-w-[220px] flex-1"><Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
            <input className="input pl-8" placeholder="Search patient or message text" aria-label="Search reminders" value={search} onChange={(e) => reset(() => setSearch(e.target.value))} /></div>
          <Select label="Channel" className="w-[150px]" value={channel} onChange={(v) => reset(() => setChannel(v))} placeholder="Any channel" options={[{ value: 'sms', label: 'SMS' }, { value: 'whatsapp', label: 'WhatsApp' }, { value: 'email', label: 'Email' }]} />
          <Select label="Language" className="w-[160px]" value={language} onChange={(v) => reset(() => setLanguage(v))} placeholder="Any language" options={reference?.languages ?? []} />
        </div>
        <div className="p-4">
          {list.isError && !list.data ? <ErrorState error={list.error} onRetry={() => void list.refetch()} /> : !list.data ? <SkeletonRows rows={4} height={120} /> : list.data.items.length === 0 ? (
            <EmptyState icon={<Bell size={22} aria-hidden />} title={tab === 'draft' ? 'No drafts waiting' : 'No reminders here'} body={tab === 'draft' ? 'Use "Generate due reminders" to draft messages for tasks that are coming up.' : 'Nothing matches these filters.'} />
          ) : (
            <div className={cx('grid gap-3 xl:grid-cols-2', list.isFetching && 'opacity-70')}>{list.data.items.map((r) => <ReminderCard key={r.id} reminder={r} showPatient />)}</div>
          )}
          {list.data && <Pagination page={list.data.page} pages={list.data.pages} total={list.data.total} onPage={setPage} />}
        </div>
      </Card>
    </div>
  );
}
