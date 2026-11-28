import type { ReactNode } from 'react';
import { ArrowDownRight, ArrowUpRight, Minus } from 'lucide-react';
import type { KpiValue } from '../types/api';
import { cx } from './ui';

/* Shared chart chrome: recessive grid and axes, text in text tokens, colour only on marks. */
export const AXIS = {
  tick: { fill: 'var(--ink-3)', fontSize: 11 },
  axisLine: { stroke: 'var(--line-strong)' },
  tickLine: false as const,
};
export const GRID = { stroke: 'var(--grid)', vertical: false as const };

interface TipEntry { name?: unknown; value?: unknown; color?: string; dataKey?: unknown; payload?: unknown }
export interface TipProps { active?: boolean; payload?: readonly TipEntry[]; label?: unknown }

/** Tooltip body shared by every chart. `fmt` formats a value; `title` formats the label. */
export function ChartTip({ active, payload, label, fmt, title, extra }: TipProps & {
  fmt?: (v: number, key: string) => string; title?: (label: unknown, row: unknown) => ReactNode; extra?: (row: unknown) => ReactNode;
}) {
  if (!active || !payload?.length) return null;
  const row = payload[0]?.payload;
  return (
    <div className="card px-3 py-2 text-[12px]" style={{ boxShadow: 'var(--shadow-lg)' }}>
      <div className="mb-1 font-semibold text-ink">{title ? title(label, row) : String(label ?? '')}</div>
      {payload.map((p, i) => (
        <div key={i} className="flex items-center justify-between gap-4 text-ink-2">
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2 w-2 rounded-sm" style={{ background: p.color }} aria-hidden />
            {String(p.name ?? p.dataKey ?? '')}
          </span>
          <span className="num font-semibold text-ink">{typeof p.value === 'number' ? (fmt ? fmt(p.value, String(p.dataKey ?? '')) : p.value.toLocaleString()) : String(p.value ?? '')}</span>
        </div>
      ))}
      {extra?.(row)}
    </div>
  );
}
/** Adapter so recharts' Tooltip `content` prop receives our typed tooltip. */
export const tip = (opts: Omit<Parameters<typeof ChartTip>[0], keyof TipProps> = {}) => (p: unknown) => <ChartTip {...(p as TipProps)} {...opts} />;

export function Legend({ items }: { items: { label: string; color: string; dashed?: boolean; shape?: 'line' | 'square' }[] }) {
  return (
    <ul className="m-0 flex list-none flex-wrap items-center gap-x-4 gap-y-1 p-0 text-[12px] text-ink-2">
      {items.map((it) => (
        <li key={it.label} className="inline-flex items-center gap-1.5">
          {it.shape === 'square' ? (
            <span className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: it.color }} aria-hidden />
          ) : (
            <svg width="18" height="6" aria-hidden><line x1="0" y1="3" x2="18" y2="3" stroke={it.color} strokeWidth="2" strokeDasharray={it.dashed ? '4 3' : undefined} /></svg>
          )}
          {it.label}
        </li>
      ))}
    </ul>
  );
}

export function Sparkline({ values, width = 96, height = 26, color = 'var(--series-1)', label }: { values: number[]; width?: number; height?: number; color?: string; label: string }) {
  if (values.length < 2) return <span className="text-[11px] text-ink-3">n/a</span>;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => [2 + (i / (values.length - 1)) * (width - 4), height - 3 - ((v - min) / span) * (height - 6)] as const);
  const [lx, ly] = pts[pts.length - 1];
  return (
    <svg width={width} height={height} role="img" aria-label={label}>
      <polyline points={pts.map((p) => p.map((n) => n.toFixed(1)).join(',')).join(' ')} fill="none" stroke={color} strokeWidth="1.75" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={lx} cy={ly} r="2.5" fill={color} stroke="var(--surface)" strokeWidth="1.5" />
    </svg>
  );
}

/** Change indicator. Direction is shown by the arrow and sign; colour only reinforces good or bad. */
export function Delta({ delta, good, format }: { delta: number | null; good: KpiValue['good_direction']; format: (v: number) => string }) {
  if (delta === null || delta === undefined) return null;
  const flat = Math.abs(delta) < 1e-9;
  const improving = !flat && good !== 'neutral' && (delta > 0) === (good === 'up');
  const worsening = !flat && good !== 'neutral' && !improving;
  const Icon = flat ? Minus : delta > 0 ? ArrowUpRight : ArrowDownRight;
  return (
    <span className="inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[11.5px] font-semibold num"
      style={{ background: improving ? 'var(--tier-low-bg)' : worsening ? 'var(--tier-critical-bg)' : 'var(--surface-2)', color: improving ? 'var(--tier-low-ink)' : worsening ? 'var(--tier-critical-ink)' : 'var(--ink-2)' }}
      title={`${improving ? 'Improving' : worsening ? 'Worsening' : 'Change'} versus the prior period`}>
      <Icon size={12} aria-hidden />
      {delta > 0 ? '+' : ''}{format(delta)}
      <span className="sr-only">{improving ? ' (improving)' : worsening ? ' (worsening)' : ''}</span>
    </span>
  );
}

export function KpiTile({ label, value, sub, delta, icon, emphasis, onClick }: { label: string; value: ReactNode; sub?: ReactNode; delta?: ReactNode; icon?: ReactNode; emphasis?: boolean; onClick?: () => void }) {
  const Comp = onClick ? 'button' : 'div';
  return (
    <Comp onClick={onClick} className={cx('card anim-rise flex flex-col gap-2 px-4 py-3.5 text-left', onClick && 'cursor-pointer transition-transform hover:-translate-y-0.5', emphasis && 'ring-1 ring-accent/30')}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-[12px] font-semibold text-ink-2">{label}</span>
        {icon && <span className="text-ink-3">{icon}</span>}
      </div>
      <div className="flex items-baseline gap-2">
        <span className="display num text-[30px] font-semibold leading-none text-ink">{value}</span>
        {delta}
      </div>
      {sub && <div className="text-[12px] leading-snug text-ink-3">{sub}</div>}
    </Comp>
  );
}
