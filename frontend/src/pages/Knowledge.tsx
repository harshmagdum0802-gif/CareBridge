import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, BookOpen, FileText, Search } from 'lucide-react';
import { api } from '../lib/api';
import { duration, humanize } from '../lib/format';
import { Button, Card, EmptyState, ErrorState, Meter, PageHeader, QueryView, Segmented, Select, SkeletonRows, cx, useDebounced } from '../components/ui';
import { Markdown } from '../components/Markdown';

function highlight(text: string, terms: string[]) {
  const clean = terms.filter((t) => t.length > 1).map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  if (!clean.length) return text;
  const parts = text.split(new RegExp(`(${clean.join('|')})`, 'gi'));
  return parts.map((p, i) => (i % 2 === 1 ? <mark key={i} className="rounded-sm px-0.5" style={{ background: 'var(--tier-moderate-bg)', color: 'inherit' }}>{p}</mark> : p));
}

export default function Knowledge() {
  const [sp, setSp] = useSearchParams();
  const docId = sp.get('doc');
  const [query, setQuery] = useState(sp.get('q') ?? '');
  const [category, setCategory] = useState('');
  const [docView, setDocView] = useState<'document' | 'chunks'>('document');
  const q = useDebounced(query.trim(), 300);
  const docs = useQuery({ queryKey: ['kb-docs', ''], queryFn: () => api.kbDocuments(), staleTime: Infinity });
  const search = useQuery({ queryKey: ['kb-search', q, category], queryFn: () => api.kbSearch(q, 8, category || undefined), enabled: q.length >= 2 });
  const doc = useQuery({ queryKey: ['kb-doc', docId], queryFn: () => api.kbDocument(docId!), enabled: !!docId, staleTime: Infinity });
  const categories = useMemo(() => [...new Set((docs.data ?? []).map((d) => d.category))].sort(), [docs.data]);
  const visible = (docs.data ?? []).filter((d) => !category || d.category === category);
  const open = (id: string | null) => setSp(id ? { doc: id } : {}, { replace: false });

  return (
    <div>
      <PageHeader eyebrow="RAG knowledge base" title="Clinical knowledge base" description="The hospital protocols that ground every plan, summary and chat answer. Search runs locally: BM25 and TF-IDF rankings fused by reciprocal rank, no external service." />
      <Card className="mb-4">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[260px] flex-1"><Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
            <input className="input !py-2.5 pl-10 !text-[14px]" placeholder="Search the protocols, for example: insulin dose change teach-back" aria-label="Search the knowledge base" value={query} onChange={(e) => setQuery(e.target.value)} /></div>
          <Select label="Category" className="w-[190px]" value={category} onChange={setCategory} placeholder="All categories" options={categories.map((c) => ({ value: c, label: humanize(c) }))} />
        </div>
        {q.length >= 2 && (
          <div className="mt-4" aria-live="polite">
            <QueryView query={search} skeleton={<SkeletonRows rows={3} height={84} />} compact>
              {(r) => (
                <>
                  <p className="mb-2 text-[12px] text-ink-3 num">{r.results.length} of {r.total_chunks} passages · {r.method} · {duration(r.duration_ms)}</p>
                  {r.results.length === 0 ? <p className="py-4 text-center text-[13px] text-ink-3">No passage matches "{r.query}". Try clinical terms such as a condition, a medication or a follow-up step.</p> : (
                    <ol className="m-0 list-none space-y-2 p-0">
                      {r.results.map((x, i) => (
                        <li key={x.chunk_id} className="rounded-xl border border-line p-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="chip num">#{i + 1}</span>
                            <button type="button" className="text-[14px] font-semibold hover:underline" onClick={() => open(x.doc_id)}>{x.doc_title}</button>
                            <span className="text-[12.5px] text-ink-3">{x.section}</span><span className="chip ml-auto">{humanize(x.category)}</span>
                          </div>
                          <p className="mb-2 mt-1.5 text-[13.5px] leading-relaxed text-ink-2">{highlight(x.snippet, x.matched_terms)}</p>
                          <div className="grid max-w-[560px] grid-cols-[84px_1fr_44px] items-center gap-x-2 gap-y-1 text-[11.5px] text-ink-3">
                            <span className="font-semibold text-ink-2">Hybrid score</span><Meter value={x.score * 100} label="Hybrid score" /><span className="num text-right font-semibold text-ink">{x.score.toFixed(2)}</span>
                            <span>BM25</span><Meter value={x.bm25_score} max={Math.max(...r.results.map((y) => y.bm25_score), 0.0001)} color="var(--series-1)" label="BM25 score" /><span className="num text-right">{x.bm25_score.toFixed(2)}</span>
                            <span>TF-IDF cosine</span><Meter value={x.tfidf_score} max={Math.max(...r.results.map((y) => y.tfidf_score), 0.0001)} color="var(--series-3)" label="TF-IDF score" /><span className="num text-right">{x.tfidf_score.toFixed(2)}</span>
                          </div>
                          {x.matched_terms.length > 0 && <div className="mt-2 flex flex-wrap gap-1">{x.matched_terms.slice(0, 10).map((t) => <span key={t} className="chip">{t}</span>)}</div>}
                        </li>
                      ))}
                    </ol>
                  )}
                </>
              )}
            </QueryView>
          </div>
        )}
      </Card>

      {docId ? (
        <Card title={doc.data?.title ?? 'Document'} subtitle={doc.data ? `${humanize(doc.data.category)} · updated ${doc.data.updated_at} · ${doc.data.word_count.toLocaleString()} words in ${doc.data.chunk_count} passages` : undefined}
          actions={<><Segmented label="Document view" value={docView} onChange={setDocView} options={[{ value: 'document', label: 'Document' }, { value: 'chunks', label: 'Indexed passages' }]} /><Button icon={<ArrowLeft size={13} aria-hidden />} onClick={() => open(null)}>All documents</Button></>}>
          <QueryView query={doc}>
            {(d) => (
              <>
                <p className="mb-3 rounded-lg bg-surface-2 px-3 py-2 text-[12.5px] text-ink-2"><b>Source:</b> {d.source}</p>
                <div className="mb-3 flex flex-wrap gap-1">{d.tags.map((t) => <span key={t} className="chip">{t}</span>)}</div>
                {docView === 'document' ? <Markdown text={d.content} className="max-w-[78ch] text-[14.5px] leading-relaxed" /> : (
                  <ol className="m-0 list-none space-y-2 p-0">{d.chunks.map((c) => (
                    <li key={c.chunk_id} className="rounded-xl border border-line p-3"><div className="mb-1 flex flex-wrap items-center gap-2"><span className="chip">{c.chunk_id}</span><span className="text-[12.5px] font-semibold">{c.section}</span><span className="ml-auto text-[11.5px] text-ink-3 num">{c.text.split(/\s+/).length} words</span></div>
                      <Markdown text={c.text} className="text-[13px] text-ink-2" /></li>))}</ol>
                )}
              </>
            )}
          </QueryView>
        </Card>
      ) : docs.isError ? <Card><ErrorState error={docs.error} onRetry={() => void docs.refetch()} /></Card> : !docs.data ? <SkeletonRows rows={4} height={110} /> : visible.length === 0 ? (
        <Card><EmptyState icon={<BookOpen size={22} aria-hidden />} title="No documents in this category" /></Card>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {visible.map((d) => (
            <button key={d.doc_id} type="button" onClick={() => open(d.doc_id)} className={cx('card anim-rise flex flex-col px-4 py-3.5 text-left transition-transform hover:-translate-y-0.5')}>
              <div className="flex items-start justify-between gap-2"><span className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent-soft text-accent-text"><FileText size={15} aria-hidden /></span><span className="chip">{humanize(d.category)}</span></div>
              <div className="display mt-2 text-[16.5px] font-semibold leading-snug">{d.title}</div>
              <p className="mt-1 line-clamp-3 flex-1 text-[12.5px] text-ink-2">{d.summary}</p>
              <div className="mt-2 flex flex-wrap gap-1">{d.tags.slice(0, 4).map((t) => <span key={t} className="chip">{t}</span>)}</div>
              <div className="mt-2 text-[11.5px] text-ink-3 num">{d.chunk_count} passages · {d.word_count.toLocaleString()} words · updated {d.updated_at}</div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
