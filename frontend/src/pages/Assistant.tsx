import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, Search, UserRound, X } from 'lucide-react';
import type { PatientListItem } from '../types/api';
import { api } from '../lib/api';
import { useSession } from '../lib/session';
import { Button, Card, PageHeader, cx, useDebounced } from '../components/ui';
import { ChatPanel } from '../components/ChatPanel';
import { TierBadge } from '../components/risk';

export default function Assistant() {
  const { status } = useSession();
  const [patient, setPatient] = useState<PatientListItem | null>(null);
  const [search, setSearch] = useState('');
  const q = useDebounced(search.trim(), 250);
  const results = useQuery({ queryKey: ['assistant-patients', q], queryFn: () => api.patients({ q, cohort: 'active', page_size: 6 }), enabled: q.length >= 2 });
  const docs = useQuery({ queryKey: ['kb-docs', ''], queryFn: () => api.kbDocuments(), staleTime: Infinity });
  const kb = status?.knowledge_base;

  return (
    <div>
      <PageHeader eyebrow="Retrieval-augmented" title="Care assistant" description="Ask about protocols, or scope the conversation to one patient. Every answer cites the passages it used, and the assistant declines when the knowledge base has nothing relevant."
        actions={<Link to="/knowledge" className="btn btn-secondary"><BookOpen size={14} aria-hidden /> Browse the knowledge base</Link>} />
      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,8fr)_minmax(0,4fr)]">
        <Card bodyClassName="flex flex-col" className="min-h-[560px]">
          <div className="mb-3 flex flex-wrap items-center gap-2 border-b border-line pb-3">
            <span className="eyebrow">Scope</span>
            {patient ? (
              <span className="inline-flex items-center gap-2 rounded-lg bg-accent-soft px-2.5 py-1.5 text-[13px] font-semibold text-accent-text">
                <UserRound size={14} aria-hidden /> {patient.name} · {patient.mrn}{patient.risk && <TierBadge tier={patient.risk.effective_tier} size="sm" />}
                <button type="button" aria-label="Remove patient scope" onClick={() => setPatient(null)}><X size={13} aria-hidden /></button>
              </span>
            ) : <span className="chip">Knowledge base only</span>}
            <div className="relative ml-auto w-full sm:w-[280px]">
              <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
              <input className="input pl-8" placeholder="Scope to a patient: name or MRN" aria-label="Find a patient to scope the chat" value={search} onChange={(e) => setSearch(e.target.value)} />
              {q.length >= 2 && (
                <ul className="card absolute left-0 right-0 top-full z-20 m-0 mt-1 max-h-64 list-none overflow-y-auto p-1" style={{ boxShadow: 'var(--shadow-lg)' }}>
                  {results.isFetching && <li className="px-2.5 py-2 text-[12.5px] text-ink-3">Searching...</li>}
                  {results.isError && <li className="px-2.5 py-2 text-[12.5px] text-ink-3">Patient search is unavailable.</li>}
                  {results.data?.items.map((p) => (
                    <li key={p.encounter_id}><button type="button" className="flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] hover:bg-surface-2" onClick={() => { setPatient(p); setSearch(''); }}>
                      <span className="min-w-0"><span className="block truncate font-semibold">{p.name}</span><span className="block truncate text-[11.5px] text-ink-3">{p.mrn} · {p.department}</span></span>{p.risk && <TierBadge tier={p.risk.effective_tier} size="sm" />}</button></li>
                  ))}
                  {results.data && results.data.items.length === 0 && <li className="px-2.5 py-2 text-[12.5px] text-ink-3">No active patient matches.</li>}
                </ul>
              )}
            </div>
          </div>
          <ChatPanel key={patient?.encounter_id ?? 'kb'} encounterId={patient?.encounter_id} patientName={patient?.name} className="min-h-[440px] flex-1" />
        </Card>

        <div className="space-y-4">
          <Card title="How answers are grounded">
            <ol className="m-0 list-decimal space-y-2 pl-5 text-[13px] text-ink-2">
              <li>Your question is searched against the hospital protocols with a hybrid of BM25 keyword ranking and TF-IDF similarity.</li>
              <li>The best passages{patient ? ' and the patient record' : ''} are handed to the {status?.llm.mode === 'live' ? 'LLM' : 'offline answer engine'}.</li>
              <li>The answer cites each passage as a chip. Select a chip to read the source text.</li>
              <li>If nothing relevant is found, the assistant says so instead of improvising clinical guidance.</li>
            </ol>
            {kb && <div className="mt-3 flex flex-wrap gap-1.5"><span className="chip num">{kb.documents} documents</span><span className="chip num">{kb.chunks} passages</span><span className="chip num">{kb.vocabulary.toLocaleString()} terms</span></div>}
          </Card>
          <Card title="Protocols in the knowledge base" actions={<Link to="/knowledge" className="btn btn-ghost btn-sm">All</Link>}>
            <ul className="m-0 list-none space-y-1 p-0">
              {(docs.data ?? []).slice(0, 9).map((d) => <li key={d.doc_id}><Link to={`/knowledge?doc=${d.doc_id}`} className={cx('flex items-center justify-between gap-2 rounded-md px-2 py-1.5 text-[13px] hover:bg-surface-2')}><span className="truncate">{d.title}</span><span className="chip">{d.category}</span></Link></li>)}
              {docs.isError && <li className="text-[12.5px] text-ink-3">The document list could not be loaded. <Button size="sm" variant="ghost" onClick={() => void docs.refetch()}>Retry</Button></li>}
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}
