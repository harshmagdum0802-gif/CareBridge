import { useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  BedDouble, Bell, BookOpen, Bot, ChevronDown, ClipboardCheck, Command, CornerDownLeft, Cpu, FlaskConical, LayoutDashboard, ListChecks, MessageSquare, Moon,
  ScrollText, Search, Settings, ShieldAlert, Sparkles, Stethoscope, Sun, UserPlus, Users, Check, LogOut,
} from 'lucide-react';
import type { User } from '../types/api';
import { api } from '../lib/api';
import { PERSONA_LABEL, ROLE_LABEL, personaOf, useSession } from '../lib/session';
import type { Persona } from '../lib/session';
import { Avatar, cx, useDebounced } from './ui';
import { TierBadge } from './risk';

interface NavItem { to: string; label: string; icon: typeof Bot; personas: Persona[]; badge?: 'reviews' | 'overdue' }
const ALL: Persona[] = ['coordinator', 'clinician', 'admin'];
const NAV: { group: string; items: NavItem[] }[] = [
  { group: 'Care', items: [
    { to: '/', label: 'Command centre', icon: LayoutDashboard, personas: ALL },
    { to: '/worklist', label: 'Worklist', icon: ListChecks, personas: ALL },
    { to: '/review', label: 'Clinician review', icon: ClipboardCheck, personas: ALL, badge: 'reviews' },
    { to: '/followups', label: 'Follow-up tracker', icon: Stethoscope, personas: ALL, badge: 'overdue' },
    { to: '/reminders', label: 'Reminders', icon: Bell, personas: ['coordinator', 'admin'] },
    { to: '/patients', label: 'Patients', icon: Users, personas: ALL },
    { to: '/ingest', label: 'Patient intake', icon: UserPlus, personas: ['coordinator', 'admin'] },
  ] },
  { group: 'Intelligence', items: [
    { to: '/assistant', label: 'Care assistant', icon: MessageSquare, personas: ALL },
    { to: '/knowledge', label: 'Knowledge base', icon: BookOpen, personas: ALL },
    { to: '/agents', label: 'AI care team', icon: Bot, personas: ['clinician', 'admin'] },
    { to: '/capacity', label: 'Capacity planner', icon: BedDouble, personas: ['coordinator', 'admin'] },
    { to: '/model', label: 'Model card', icon: FlaskConical, personas: ['clinician', 'admin'] },
  ] },
  { group: 'Governance', items: [
    { to: '/audit', label: 'Audit log', icon: ScrollText, personas: ['clinician', 'admin'] },
    { to: '/settings', label: 'System status', icon: Settings, personas: ALL },
  ] },
];
const ALL_ITEMS = NAV.flatMap((g) => g.items);

function LlmBadge() {
  const { status } = useSession();
  const nav = useNavigate();
  if (!status) return <span className="skeleton h-7 w-28" aria-hidden />;
  const live = status.llm.mode === 'live';
  return (
    <button type="button" onClick={() => nav('/settings')} title={status.llm.reason}
      className="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12px] font-semibold transition-colors hover:brightness-95"
      style={{ background: live ? 'var(--accent-soft)' : 'var(--surface-2)', color: live ? 'var(--accent-text)' : 'var(--ink-2)', borderColor: live ? 'transparent' : 'var(--line)' }}
      aria-label={live ? `AI mode: live LLM, model ${status.llm.model ?? 'unknown'}` : 'AI mode: offline engine, no LLM calls'}>
      {live ? <Sparkles size={13} aria-hidden /> : <Cpu size={13} aria-hidden />}
      <span className="hidden md:inline">{live ? `Live LLM · ${status.llm.model ?? ''}` : 'Offline engine'}</span>
      <span className="md:hidden">{live ? 'Live' : 'Offline'}</span>
    </button>
  );
}

function UserSwitcher() {
  const { user, users, switchUser, persona, signOut } = useSession();
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', key);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', key); };
  }, [open]);
  const groups = useMemo(() => {
    const g: Record<Persona, User[]> = { clinician: [], coordinator: [], admin: [] };
    users.forEach((u) => g[personaOf(u.role)].push(u));
    return g;
  }, [users]);
  return (
    <div className="relative" ref={ref}>
      <button type="button" className="flex items-center gap-2 rounded-lg border border-line bg-surface px-2 py-1 text-left hover:bg-surface-2" onClick={() => setOpen((o) => !o)} aria-haspopup="listbox" aria-expanded={open} aria-label="Switch role and user">
        <Avatar user={user} size={28} />
        <span className="hidden min-w-0 sm:block">
          <span className="block max-w-[150px] truncate text-[12.5px] font-semibold leading-tight">{user?.name ?? 'Loading...'}</span>
          <span className="block text-[11px] leading-tight text-ink-3">{PERSONA_LABEL[persona]} view</span>
        </span>
        <ChevronDown size={14} className="text-ink-3" aria-hidden />
      </button>
      {open && (
        <div className="card anim-rise absolute right-0 top-full z-40 mt-2 max-h-[70vh] w-[300px] overflow-y-auto p-2" style={{ boxShadow: 'var(--shadow-lg)' }} role="listbox" aria-label="Staff members">
          <p className="px-2 pb-1 pt-1 text-[11.5px] text-ink-3">Demo sign-in: pick a seeded staff member. Navigation and review permissions follow the role.</p>
          {(['coordinator', 'clinician', 'admin'] as Persona[]).map((p) => groups[p].length > 0 && (
            <div key={p}>
              <div className="eyebrow px-2 pb-1 pt-2.5">{PERSONA_LABEL[p]}</div>
              {groups[p].map((u) => (
                <button key={u.id} type="button" role="option" aria-selected={u.id === user?.id} onClick={() => { switchUser(u.id); setOpen(false); }}
                  className={cx('flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left hover:bg-surface-2', u.id === user?.id && 'bg-surface-2')}>
                  <Avatar user={u} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] font-semibold">{u.name}</span>
                    <span className="block truncate text-[11.5px] text-ink-3">{u.title || ROLE_LABEL[u.role]}{u.department ? ` · ${u.department}` : ''}</span>
                  </span>
                  {u.id === user?.id && <Check size={14} className="text-accent-text" aria-hidden />}
                </button>
              ))}
            </div>
          ))}
          {users.length === 0 && <p className="px-2 py-3 text-[12.5px] text-ink-3">Staff list unavailable: the API is not responding.</p>}
          <div className="mt-2 border-t border-line pt-2">
            <button type="button" onClick={() => { setOpen(false); signOut(); nav('/login', { replace: true }); }}
              className="flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left text-[13px] font-semibold text-ink-2 hover:bg-surface-2 hover:text-ink">
              <LogOut size={15} aria-hidden /> Sign out
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const nav = useNavigate();
  const [q, setQ] = useState('');
  const [idx, setIdx] = useState(0);
  const dq = useDebounced(q.trim(), 220);
  const patients = useQuery({
    queryKey: ['palette-patients', dq],
    queryFn: () => api.patients({ q: dq, cohort: 'all', page_size: 7 }),
    enabled: open && dq.length >= 2,
    staleTime: 30_000,
  });
  useEffect(() => { if (open) { setQ(''); setIdx(0); } }, [open]);
  const pages = useMemo(() => ALL_ITEMS.filter((i) => !q.trim() || i.label.toLowerCase().includes(q.trim().toLowerCase())), [q]);
  const rows = useMemo(() => {
    const r: { key: string; go: string; node: ReactNode }[] = [];
    (dq.length >= 2 ? patients.data?.items ?? [] : []).forEach((p) => r.push({
      key: `p${p.encounter_id}`, go: `/encounters/${p.encounter_id}`,
      node: (<><Users size={15} className="text-ink-3" aria-hidden /><span className="min-w-0 flex-1"><span className="block truncate text-[13.5px] font-semibold">{p.name}</span>
        <span className="block truncate text-[12px] text-ink-3">{p.mrn} · {p.age} {p.gender} · {p.department} · {p.primary_diagnosis}</span></span>{p.risk && <TierBadge tier={p.risk.effective_tier} score={p.risk.risk_score} size="sm" />}</>),
    }));
    pages.forEach((i) => r.push({ key: i.to, go: i.to, node: (<><i.icon size={15} className="text-ink-3" aria-hidden /><span className="flex-1 text-[13.5px]">{i.label}</span><span className="text-[11px] text-ink-3">Go to</span></>) }));
    return r;
  }, [patients.data, pages, dq]);
  useEffect(() => setIdx(0), [rows.length]);
  if (!open) return null;
  const go = (to: string) => { onClose(); nav(to); };
  return (
    <div className="no-print fixed inset-0 z-[60] flex items-start justify-center p-4 pt-[12vh] anim-fade" style={{ background: 'rgb(10 16 15 / 0.5)' }} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div role="dialog" aria-modal="true" aria-label="Search patients and pages" className="card w-full max-w-[600px] overflow-hidden anim-rise" style={{ boxShadow: 'var(--shadow-lg)' }}>
        <div className="flex items-center gap-2.5 border-b border-line px-4">
          <Search size={17} className="text-ink-3" aria-hidden />
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search patients by name, MRN or diagnosis, or jump to a page" aria-label="Search"
            className="h-12 flex-1 bg-transparent text-[15px] outline-none placeholder:text-ink-3" role="combobox" aria-expanded aria-controls="palette-list"
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') { e.preventDefault(); setIdx((i) => Math.min(i + 1, rows.length - 1)); }
              else if (e.key === 'ArrowUp') { e.preventDefault(); setIdx((i) => Math.max(i - 1, 0)); }
              else if (e.key === 'Enter' && rows[idx]) { e.preventDefault(); go(rows[idx].go); }
              else if (e.key === 'Escape') onClose();
            }} />
          <kbd className="chip">Esc</kbd>
        </div>
        <ul id="palette-list" role="listbox" className="m-0 max-h-[52vh] list-none overflow-y-auto p-2">
          {patients.isFetching && dq.length >= 2 && <li className="px-3 py-2 text-[12.5px] text-ink-3">Searching patients...</li>}
          {patients.isError && <li className="px-3 py-2 text-[12.5px]" style={{ color: 'var(--tier-critical-ink)' }}>Patient search is unavailable right now.</li>}
          {rows.map((r, i) => (
            <li key={r.key} role="option" aria-selected={i === idx}>
              <button type="button" onMouseEnter={() => setIdx(i)} onClick={() => go(r.go)} className={cx('flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left', i === idx && 'bg-surface-2')}>{r.node}</button>
            </li>
          ))}
          {rows.length === 0 && !patients.isFetching && <li className="px-3 py-6 text-center text-[13px] text-ink-3">No patients or pages match "{q}".</li>}
        </ul>
        <div className="flex items-center gap-3 border-t border-line px-4 py-2 text-[11.5px] text-ink-3">
          <span className="inline-flex items-center gap-1"><CornerDownLeft size={11} aria-hidden /> open</span><span>Up / Down to move</span><span className="ml-auto">Searches active and historical cohorts</span>
        </div>
      </div>
    </div>
  );
}

export function Shell() {
  const { persona, status, theme, toggleTheme } = useSession();
  const [palette, setPalette] = useState(false);
  const loc = useLocation();
  const mainRef = useRef<HTMLElement>(null);
  const reviewStats = useQuery({ queryKey: ['review-stats'], queryFn: api.reviewStats, refetchInterval: 60_000 });
  const fuSummary = useQuery({ queryKey: ['followup-summary', 'all'], queryFn: () => api.followupSummary(), refetchInterval: 60_000 });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setPalette((p) => !p); }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);
  useEffect(() => { mainRef.current?.scrollTo({ top: 0 }); }, [loc.pathname]);

  const badge = (b: NavItem['badge']) => (b === 'reviews' ? reviewStats.data?.pending_total : b === 'overdue' ? fuSummary.data?.overdue : undefined);
  const disclaimer = status?.disclaimer ?? 'Clinical decision support on de-identified public data. Synthetic names and contacts. Clinician review required.';

  return (
    <div className="flex h-full flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-[80] focus:rounded-lg focus:bg-surface focus:px-3 focus:py-2">Skip to content</a>
      <div className="no-print flex items-center justify-center gap-2 px-4 py-1.5 text-center text-[12px] font-medium" role="note" style={{ background: 'var(--ink)', color: 'var(--bg)' }}>
        <ShieldAlert size={13} className="shrink-0" aria-hidden /> <span>{disclaimer}</span>
      </div>
      <div className="flex min-h-0 flex-1">
        <nav className="no-print flex w-[68px] shrink-0 flex-col border-r border-line bg-surface xl:w-[236px]" aria-label="Primary">
          <div className="flex h-[60px] items-center gap-2.5 px-4">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-accent text-accent-ink">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden><path d="M2 15c3.5 0 3.5-7 7-7s3.5 7 7 7 3.5-7 6-7" /></svg>
            </span>
            <span className="hidden xl:block">
              <span className="display block text-[17px] font-semibold leading-none">CareBridge</span>
              <span className="block text-[11px] leading-tight text-ink-3">Readmission intelligence</span>
            </span>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-4">
            {NAV.map((g) => {
              const items = g.items.filter((i) => i.personas.includes(persona));
              if (!items.length) return null;
              return (
                <div key={g.group} className="mt-3">
                  <div className="eyebrow hidden px-2.5 pb-1.5 xl:block">{g.group}</div>
                  <ul className="m-0 list-none space-y-0.5 p-0">
                    {items.map((i) => {
                      const n = badge(i.badge);
                      return (
                        <li key={i.to}>
                          <NavLink to={i.to} end={i.to === '/'} title={i.label}
                            className={({ isActive }) => cx('relative flex items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-[13.5px] font-medium transition-colors', 'justify-center xl:justify-start',
                              isActive ? 'bg-accent-soft font-semibold text-accent-text' : 'text-ink-2 hover:bg-surface-2 hover:text-ink')}>
                            <i.icon size={17} aria-hidden />
                            <span className="hidden flex-1 xl:inline">{i.label}</span>
                            <span className="sr-only xl:hidden">{i.label}</span>
                            {n !== undefined && n > 0 && (
                              <span className="num absolute right-1 top-0.5 rounded-full px-1.5 text-[10.5px] font-bold xl:static" style={{ background: i.badge === 'overdue' ? 'var(--tier-critical-bg)' : 'var(--tier-moderate-bg)', color: i.badge === 'overdue' ? 'var(--tier-critical-ink)' : 'var(--tier-moderate-ink)' }}
                                aria-label={i.badge === 'overdue' ? `${n} overdue tasks` : `${n} items awaiting review`}>{n}</span>
                            )}
                          </NavLink>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              );
            })}
          </div>
          <div className="hidden border-t border-line px-4 py-3 text-[11px] leading-snug text-ink-3 xl:block">
            {status?.hospital_name ?? 'CareBridge General Hospital'}<br />
            Model {status?.model.model_version ?? (status ? 'not trained' : '...')}
          </div>
        </nav>

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="no-print flex h-[60px] shrink-0 items-center gap-3 border-b border-line bg-surface px-4 lg:px-6">
            <button type="button" onClick={() => setPalette(true)} className="flex h-9 min-w-0 flex-1 items-center gap-2.5 rounded-[10px] border border-line bg-surface-2 px-3 text-left text-[13px] text-ink-3 hover:border-line-strong sm:max-w-[420px]" aria-label="Search patients and pages (Control K)">
              <Search size={15} aria-hidden /><span className="flex-1 truncate">Search patients, MRN, pages...</span>
              <kbd className="hidden items-center gap-0.5 rounded-md border border-line bg-surface px-1.5 text-[11px] sm:inline-flex"><Command size={10} aria-hidden />K</kbd>
            </button>
            <div className="ml-auto flex items-center gap-2">
              <LlmBadge />
              <button type="button" className="btn btn-ghost btn-sm" onClick={toggleTheme} aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}>
                {theme === 'dark' ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}
              </button>
              <UserSwitcher />
            </div>
          </header>
          <main id="main" ref={mainRef} className="min-h-0 flex-1 overflow-y-auto" tabIndex={-1}>
            <div className="mx-auto w-full max-w-[1480px] px-4 py-6 lg:px-8"><Outlet /></div>
          </main>
        </div>
      </div>
      <CommandPalette open={palette} onClose={() => setPalette(false)} />
    </div>
  );
}
