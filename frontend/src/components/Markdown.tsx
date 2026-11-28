import { createContext, useCallback, useContext, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { BookOpen, ExternalLink, Quote } from 'lucide-react';
import type { Citation } from '../types/api';
import { api } from '../lib/api';
import { Drawer, Skeleton, cx } from './ui';

/* ---- Citation drawer: any [C#] chip anywhere opens the retrieved source passage --- */
const CiteCtx = createContext<(c: Citation) => void>(() => undefined);
export const useOpenCitation = () => useContext(CiteCtx);

export function CitationProvider({ children }: { children: ReactNode }) {
  const [cite, setCite] = useState<Citation | null>(null);
  const open = useCallback((c: Citation) => setCite(c), []);
  return (
    <CiteCtx.Provider value={open}>
      {children}
      <Drawer open={cite !== null} onClose={() => setCite(null)} title={cite?.doc_title ?? ''} subtitle={cite ? `Evidence ${cite.id} · ${cite.section}` : undefined}>
        {cite && <CitationBody cite={cite} onNavigate={() => setCite(null)} />}
      </Drawer>
    </CiteCtx.Provider>
  );
}

function CitationBody({ cite, onNavigate }: { cite: Citation; onNavigate: () => void }) {
  const doc = useQuery({ queryKey: ['kb-doc', cite.doc_id], queryFn: () => api.kbDocument(cite.doc_id), staleTime: Infinity, retry: false });
  const chunk = doc.data?.chunks.find((c) => c.chunk_id === cite.chunk_id);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-1.5">
        <span className="chip num">Retrieval score {cite.score.toFixed(2)}</span>
        <span className="chip">{cite.chunk_id}</span>
        {doc.data && <span className="chip">{doc.data.category}</span>}
      </div>
      <div>
        <div className="eyebrow mb-1.5 flex items-center gap-1.5"><Quote size={12} aria-hidden /> Retrieved passage</div>
        <blockquote className="m-0 rounded-xl border-l-[3px] bg-surface-2 px-4 py-3 text-[13.5px] leading-relaxed" style={{ borderColor: 'var(--accent)' }}>
          {doc.isLoading ? <Skeleton style={{ height: 80 }} /> : chunk ? <Markdown text={chunk.text} /> : cite.snippet}
        </blockquote>
      </div>
      {doc.data && (
        <div className="text-[12.5px] text-ink-2">
          <div className="eyebrow mb-1">Source</div>
          <p className="m-0">{doc.data.source}</p>
          <p className="mt-1 text-ink-3">Updated {doc.data.updated_at} · {doc.data.chunk_count} passages · {doc.data.word_count.toLocaleString()} words</p>
        </div>
      )}
      <Link to={`/knowledge?doc=${encodeURIComponent(cite.doc_id)}`} onClick={onNavigate} className="btn btn-secondary btn-sm">
        <BookOpen size={13} aria-hidden /> Open full document <ExternalLink size={12} aria-hidden />
      </Link>
    </div>
  );
}

export function CitationChip({ cite, label }: { cite: Citation; label?: string }) {
  const open = useOpenCitation();
  return (
    <button type="button" onClick={(e) => { e.stopPropagation(); open(cite); }}
      className="mx-0.5 inline-flex items-center rounded-md px-1.5 align-baseline text-[11px] font-bold leading-[1.5] transition-colors hover:brightness-95"
      style={{ background: 'var(--accent-soft)', color: 'var(--accent-text)' }}
      title={`${cite.doc_title}: ${cite.section}`} aria-label={`Open evidence ${cite.id}: ${cite.doc_title}, ${cite.section}`}>
      {label ?? cite.id}
    </button>
  );
}

export function CitationList({ citations, title = 'Evidence' }: { citations: Citation[]; title?: string }) {
  const open = useOpenCitation();
  if (!citations.length) return null;
  return (
    <div>
      <div className="eyebrow mb-1.5">{title}</div>
      <ul className="m-0 list-none space-y-1.5 p-0">
        {citations.map((c) => (
          <li key={`${c.id}-${c.chunk_id}`}>
            <button type="button" onClick={() => open(c)} className="flex w-full items-start gap-2 rounded-lg border border-line bg-surface px-2.5 py-2 text-left transition-colors hover:bg-surface-2">
              <span className="mt-0.5 rounded-md px-1.5 text-[11px] font-bold" style={{ background: 'var(--accent-soft)', color: 'var(--accent-text)' }}>{c.id}</span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[12.5px] font-semibold text-ink">{c.doc_title}</span>
                <span className="block truncate text-[11.5px] text-ink-3">{c.section}</span>
              </span>
              <span className="num mt-0.5 text-[11px] text-ink-3" title="Retrieval score">{c.score.toFixed(2)}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/* ---- Small, dependency-free markdown renderer with [C#] citation markers --------- */
function inline(text: string, cites: Map<string, Citation>, keyBase: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|`[^`]+`|\[C\d+(?:\s*,\s*C\d+)*\])/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const tok = m[0];
    const key = `${keyBase}-${i++}`;
    if (tok.startsWith('**')) out.push(<strong key={key}>{tok.slice(2, -2)}</strong>);
    else if (tok.startsWith('`')) out.push(<code key={key}>{tok.slice(1, -1)}</code>);
    else if (tok.startsWith('[C')) {
      tok.slice(1, -1).split(',').map((s) => s.trim()).forEach((id, j) => {
        const c = cites.get(id);
        out.push(c ? <CitationChip key={`${key}-${j}`} cite={c} /> : <sup key={`${key}-${j}`} className="text-ink-3">[{id}]</sup>);
      });
    } else out.push(<em key={key}>{tok.slice(1, -1)}</em>);
    last = m.index + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function Markdown({ text, citations, className }: { text: string | null | undefined; citations?: Citation[]; className?: string }) {
  const blocks = useMemo(() => {
    const cites = new Map((citations ?? []).map((c) => [c.id, c]));
    const lines = (text ?? '').replace(/\r/g, '').split('\n');
    const out: ReactNode[] = [];
    let para: string[] = [];
    let list: { ordered: boolean; items: string[] } | null = null;
    let table: string[][] | null = null;
    const flush = () => {
      const k = out.length;
      if (para.length) out.push(<p key={`p${k}`}>{inline(para.join(' '), cites, `p${k}`)}</p>);
      if (list) {
        const L = list.ordered ? 'ol' : 'ul';
        out.push(<L key={`l${k}`}>{list.items.map((it, i) => <li key={i}>{inline(it, cites, `l${k}-${i}`)}</li>)}</L>);
      }
      if (table && table.length) {
        const [head, ...rows] = table;
        out.push(
          <div key={`t${k}`} className="overflow-x-auto"><table>
            <thead><tr>{head.map((h, i) => <th key={i}>{inline(h, cites, `th${k}-${i}`)}</th>)}</tr></thead>
            <tbody>{rows.map((r, ri) => <tr key={ri}>{r.map((c, ci) => <td key={ci}>{inline(c, cites, `td${k}-${ri}-${ci}`)}</td>)}</tr>)}</tbody>
          </table></div>,
        );
      }
      para = [];
      list = null;
      table = null;
    };
    for (const rawLine of lines) {
      const line = rawLine.trimEnd();
      const h = /^(#{1,6})\s+(.*)$/.exec(line);
      const ul = /^\s*[-*•]\s+(.*)$/.exec(line);
      const ol = /^\s*\d+[.)]\s+(.*)$/.exec(line);
      if (!line.trim()) flush();
      else if (h) {
        flush();
        const H = h[1].length <= 2 ? 'h4' : 'h5';
        out.push(<H key={`h${out.length}`}>{inline(h[2], cites, `h${out.length}`)}</H>);
      } else if (line.trim().startsWith('|')) {
        if (para.length || list) flush();
        const cells = line.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
        if (!cells.every((c) => /^:?-{2,}:?$/.test(c))) (table ??= []).push(cells);
      } else if (ul || ol) {
        const ordered = !!ol;
        if (para.length || table || (list && list.ordered !== ordered)) flush();
        (list ??= { ordered, items: [] }).items.push((ul ?? ol)![1]);
      } else if (list && /^\s{2,}/.test(rawLine)) {
        list.items[list.items.length - 1] += ` ${line.trim()}`;
      } else {
        if (list || table) flush();
        para.push(line.trim());
      }
    }
    flush();
    return out;
  }, [text, citations]);
  return <div className={cx('prose-cb', className)}>{blocks}</div>;
}
