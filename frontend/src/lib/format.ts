import type { Language, RiskTier } from '../types/api';

export const TIERS: RiskTier[] = ['critical', 'high', 'moderate', 'low'];
export const TIER_LABEL: Record<RiskTier, string> = { low: 'Low', moderate: 'Moderate', high: 'High', critical: 'Critical' };
export const LANGUAGE_NAMES: Record<Language, string> = {
  en: 'English',
  hi: 'Hindi',
  mr: 'Marathi',
  ta: 'Tamil',
  te: 'Telugu',
  bn: 'Bengali',
  es: 'Spanish',
};

export function pct(fraction: number | null | undefined, digits = 1): string {
  if (fraction === null || fraction === undefined || Number.isNaN(fraction)) return 'n/a';
  return `${(fraction * 100).toFixed(digits)}%`;
}
export function num(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined || Number.isNaN(v)) return 'n/a';
  return v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
export function money(v: number | null | undefined, currency = 'USD'): string {
  if (v === null || v === undefined || Number.isNaN(v)) return 'n/a';
  try {
    return new Intl.NumberFormat('en-US', { style: 'currency', currency, maximumFractionDigits: 0, notation: Math.abs(v) >= 1e6 ? 'compact' : 'standard' }).format(v);
  } catch {
    return `${currency} ${num(v)}`;
  }
}
export function ordinal(n: number): string {
  const r = Math.round(n);
  const s = ['th', 'st', 'nd', 'rd'];
  const v = r % 100;
  return `${r}${s[(v - 20) % 10] ?? s[v] ?? s[0]}`;
}

function parse(d: string): Date {
  // Plain dates are local calendar days, timestamps are UTC.
  return d.length <= 10 ? new Date(`${d}T00:00:00`) : new Date(d);
}
export function fmtDate(d: string | null | undefined): string {
  if (!d) return 'n/a';
  const dt = parse(d);
  if (Number.isNaN(dt.getTime())) return d;
  return dt.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
}
export function fmtDay(d: string | null | undefined): string {
  if (!d) return 'n/a';
  const dt = parse(d);
  if (Number.isNaN(dt.getTime())) return d;
  return dt.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
}
export function fmtDateTime(d: string | null | undefined): string {
  if (!d) return 'n/a';
  const dt = parse(d);
  if (Number.isNaN(dt.getTime())) return d;
  return dt.toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
export function fmtMonth(period: string): string {
  const [y, m] = period.split('-').map(Number);
  if (!y || !m) return period;
  return new Date(y, m - 1, 1).toLocaleDateString('en-GB', { month: 'short', year: '2-digit' });
}
export function relTime(d: string | null | undefined): string {
  if (!d) return 'n/a';
  const diff = Date.now() - parse(d).getTime();
  const abs = Math.abs(diff);
  const future = diff < 0;
  const mins = Math.round(abs / 60000);
  let txt: string;
  if (mins < 1) return 'just now';
  if (mins < 60) txt = `${mins} min`;
  else if (mins < 60 * 24) txt = `${Math.round(mins / 60)} h`;
  else txt = `${Math.round(mins / 1440)} d`;
  return future ? `in ${txt}` : `${txt} ago`;
}
export function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '';
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}
export function hours(h: number | null | undefined): string {
  if (h === null || h === undefined) return 'n/a';
  return h < 48 ? `${h.toFixed(h < 10 ? 1 : 0)} h` : `${(h / 24).toFixed(1)} d`;
}
/** "followup_call_series" -> "Followup call series" */
export function humanize(s: string | null | undefined): string {
  if (!s) return '';
  const t = s.replace(/[_.]/g, ' ').trim();
  return t.charAt(0).toUpperCase() + t.slice(1);
}
export function todayISO(offsetDays = 0): string {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
/** <input type="datetime-local"> value -> ISO UTC string. */
export function localInputToISO(v: string): string {
  return new Date(v).toISOString().replace(/\.\d{3}Z$/, 'Z');
}
export function isoToLocalInput(v: string | null | undefined): string {
  const d = v ? new Date(v) : new Date();
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
