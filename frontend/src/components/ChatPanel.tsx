import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Bot, CornerDownLeft, LoaderCircle, RefreshCw, TriangleAlert, User } from 'lucide-react';
import type { ChatMessage } from '../types/api';
import { api, errorMessage } from '../lib/api';
import { duration } from '../lib/format';
import { Button, Callout, ModeBadge, cx } from './ui';
import { CitationChip, Markdown } from './Markdown';

/** Retrieval-augmented chat. With `encounterId` the conversation is scoped to one patient. */
export function ChatPanel({ encounterId, patientName, className }: { encounterId?: number; patientName?: string; className?: string }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sessionId, setSessionId] = useState<string | undefined>();
  const [followups, setFollowups] = useState<string[]>([]);
  const [meta, setMeta] = useState<{ ms: number; ctx: boolean } | null>(null);
  const [draft, setDraft] = useState('');
  const endRef = useRef<HTMLDivElement>(null);

  const suggestions = useQuery({ queryKey: ['chat-suggestions', encounterId ?? null], queryFn: () => api.chatSuggestions(encounterId), staleTime: 300_000 });
  const send = useMutation({
    mutationFn: (message: string) => api.chat({ message, session_id: sessionId, encounter_id: encounterId }),
    onMutate: (message) => {
      setMessages((m) => [...m, { id: -Date.now(), role: 'user', content: message, citations: [], mode: null, model: null, grounded: null, created_at: new Date().toISOString() }]);
      setDraft('');
    },
    onSuccess: (r) => {
      setSessionId(r.session_id);
      setMessages((m) => [...m.filter((x) => x.id > 0), r.user_message, r.message]);
      setFollowups(r.suggested_questions);
      setMeta({ ms: r.duration_ms, ctx: r.used_patient_context });
    },
  });

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages, send.isPending]);

  const reset = () => {
    setMessages([]);
    setSessionId(undefined);
    setFollowups([]);
    setMeta(null);
    send.reset();
  };
  const ask = (q: string) => {
    const t = q.trim();
    if (t && !send.isPending) send.mutate(t);
  };
  const chips = messages.length ? followups : suggestions.data ?? [];

  return (
    <div className={cx('flex min-h-0 flex-col', className)}>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1" aria-live="polite">
        {messages.length === 0 && (
          <div className="rounded-xl bg-surface-2 px-4 py-4 text-[13px] text-ink-2">
            <div className="display mb-1 text-[16px] font-semibold text-ink">{patientName ? `Ask about ${patientName}` : 'Ask the care assistant'}</div>
            Answers come only from the hospital knowledge base{encounterId ? ' and this patient\'s record' : ''}, with every claim cited. It offers guidance for clinicians, never treatment orders.
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} className={cx('flex gap-2.5 anim-rise', m.role === 'user' && 'flex-row-reverse')}>
            <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full" style={{ background: m.role === 'user' ? 'var(--surface-3)' : 'var(--accent-soft)', color: m.role === 'user' ? 'var(--ink-2)' : 'var(--accent-text)' }}>
              {m.role === 'user' ? <User size={14} aria-label="You" /> : <Bot size={14} aria-label="Assistant" />}
            </span>
            <div className={cx('min-w-0 max-w-[88%] rounded-2xl px-3.5 py-2.5 text-[13.5px]', m.role === 'user' ? 'bg-accent text-accent-ink' : 'border border-line bg-surface')}>
              {m.role === 'user' ? m.content : (
                <>
                  <Markdown text={m.content} citations={m.citations} />
                  {m.grounded === false && (
                    <div className="mt-2 flex items-start gap-1.5 text-[12px]" style={{ color: 'var(--tier-moderate-ink)' }}>
                      <TriangleAlert size={13} className="mt-0.5 shrink-0" aria-hidden /> Not grounded: no knowledge-base passage supports an answer, so none was improvised.
                    </div>
                  )}
                  <div className="mt-2 flex flex-wrap items-center gap-1">
                    <ModeBadge mode={m.mode} model={m.model} compact />
                    {m.citations.map((c) => <CitationChip key={`${c.id}-${c.chunk_id}`} cite={c} label={`${c.id} ${c.doc_title}`} />)}
                  </div>
                </>
              )}
            </div>
          </div>
        ))}
        {send.isPending && (
          <div className="flex items-center gap-2 text-[13px] text-ink-3"><LoaderCircle size={14} className="animate-spin" aria-hidden /> Retrieving guidance and composing an answer...</div>
        )}
        {send.isError && <Callout tone="critical" title="The assistant could not answer">{errorMessage(send.error)}</Callout>}
        <div ref={endRef} />
      </div>

      {chips.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {chips.slice(0, 5).map((q) => (
            <button key={q} type="button" className="chip cursor-pointer whitespace-normal text-left hover:border-accent hover:text-ink" onClick={() => ask(q)} disabled={send.isPending}>{q}</button>
          ))}
        </div>
      )}
      <form className="mt-3 flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); ask(draft); }}>
        <textarea className="input min-h-[44px] flex-1 resize-none" rows={2} value={draft} placeholder={encounterId ? 'Ask about this patient or a protocol...' : 'Ask about a protocol, for example home visit criteria...'}
          aria-label="Message to the care assistant" onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(draft); } }} />
        <div className="flex flex-col gap-1.5">
          <Button variant="primary" type="submit" disabled={!draft.trim()} loading={send.isPending} icon={<CornerDownLeft size={14} aria-hidden />}>Send</Button>
          {messages.length > 0 && <Button size="sm" variant="ghost" onClick={reset} icon={<RefreshCw size={12} aria-hidden />}>New chat</Button>}
        </div>
      </form>
      {meta && <div className="mt-1.5 text-[11.5px] text-ink-3 num">Answered in {duration(meta.ms)}{meta.ctx ? ' using the patient record' : ''}</div>}
    </div>
  );
}
