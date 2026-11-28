import type { ReactNode } from 'react';
import { ArrowDown, ArrowUp, CircleCheck, CircleDashed, CircleDot, CircleX, Clock, OctagonAlert, Pencil, ShieldCheck, TriangleAlert, Wrench } from 'lucide-react';
import type { DriverBrief, InterventionPriority, InterventionStatus, PlanStatus, RiskDriver, RiskReviewStatus, RiskTier, SummaryStatus, TaskStatus } from '../types/api';
import { TIER_LABEL, humanize, ordinal } from '../lib/format';
import { Badge, cx } from './ui';
import type { Tone } from './ui';

/* Tier is always encoded three ways: colour, a distinct icon shape and the written label. */
const TIER_ICON: Record<RiskTier, typeof CircleCheck> = { low: CircleCheck, moderate: CircleDot, high: TriangleAlert, critical: OctagonAlert };
export const tierColor = (t: RiskTier) => `var(--tier-${t})`;

export function TierBadge({ tier, score, size = 'md', overridden }: { tier: RiskTier; score?: number; size?: 'sm' | 'md' | 'lg'; overridden?: boolean }) {
  const Icon = TIER_ICON[tier];
  const px = size === 'lg' ? 'px-3 py-1.5 text-[13px]' : size === 'sm' ? 'px-1.5 py-0.5 text-[11px]' : 'px-2 py-1 text-[12px]';
  return (
    <span className={cx('inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg font-semibold', px)} style={{ background: `var(--tier-${tier}-bg)`, color: `var(--tier-${tier}-ink)` }}
      title={`${TIER_LABEL[tier]} readmission risk${overridden ? ' (clinician override)' : ''}`}>
      <Icon size={size === 'lg' ? 15 : 13} aria-hidden />
      <span>{TIER_LABEL[tier]}</span>
      {score !== undefined && <span className="num opacity-80" aria-label={`risk score ${score} percent`}>{score}%</span>}
      {overridden && <Pencil size={10} aria-label="clinician override" />}
    </span>
  );
}

/** Semicircular gauge on the percentile scale, where the tier policy lives (50th / 80th / 95th). */
export function RiskGauge({ probability, percentile, tier, baseline }: { probability: number; percentile: number; tier: RiskTier; baseline?: number }) {
  const R = 84;
  const cxp = 110;
  const cyp = 104;
  const pt = (p: number, r = R) => {
    const a = Math.PI * (1 - p / 100);
    return [cxp + r * Math.cos(a), cyp - r * Math.sin(a)] as const;
  };
  const arc = (from: number, to: number) => {
    const [x1, y1] = pt(from);
    const [x2, y2] = pt(to);
    return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${R} ${R} 0 0 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
  };
  const segs: { tier: RiskTier; from: number; to: number }[] = [
    { tier: 'low', from: 0, to: 49.2 },
    { tier: 'moderate', from: 50.8, to: 79.2 },
    { tier: 'high', from: 80.8, to: 94.2 },
    { tier: 'critical', from: 95.8, to: 100 },
  ];
  const p = Math.max(0, Math.min(100, percentile));
  const [nx, ny] = pt(p, R - 16);
  const [dx, dy] = pt(p, R);
  return (
    <figure className="m-0 flex flex-col items-center" aria-label={`Predicted 30-day readmission risk ${Math.round(probability * 100)} percent, ${TIER_LABEL[tier]} tier, ${ordinal(percentile)} percentile`}>
      <svg viewBox="0 0 220 122" width="100%" style={{ maxWidth: 260 }} role="img" aria-hidden>
        {segs.map((s) => (
          <path key={s.tier} d={arc(s.from, s.to)} fill="none" stroke={tierColor(s.tier)} strokeWidth={s.tier === tier ? 12 : 7} strokeLinecap="round" opacity={s.tier === tier ? 1 : 0.38} />
        ))}
        <line x1={cxp} y1={cyp} x2={nx} y2={ny} stroke="var(--ink)" strokeWidth={2.5} strokeLinecap="round" style={{ transition: 'all .5s ease' }} />
        <circle cx={cxp} cy={cyp} r={5} fill="var(--ink)" />
        <circle cx={dx} cy={dy} r={5.5} fill="var(--surface)" stroke="var(--ink)" strokeWidth={2.5} style={{ transition: 'all .5s ease' }} />
        <text x={cxp - R} y={cyp + 15} textAnchor="middle" fontSize="9" fill="var(--ink-3)">0</text>
        <text x={cxp + R} y={cyp + 15} textAnchor="middle" fontSize="9" fill="var(--ink-3)">100th</text>
      </svg>
      <figcaption className="-mt-1 text-center">
        <div className="display num text-[44px] font-semibold leading-none">{(probability * 100).toFixed(0)}<span className="text-[22px] text-ink-3">%</span></div>
        <div className="mt-1 text-[12px] text-ink-2">predicted 30-day readmission risk</div>
        <div className="mt-2 flex flex-wrap items-center justify-center gap-1.5">
          <TierBadge tier={tier} />
          <span className="chip num">{ordinal(percentile)} percentile</span>
          {baseline !== undefined && <span className="chip num" title="Average readmission rate in the training data">average {(baseline * 100).toFixed(0)}%</span>}
        </div>
      </figcaption>
    </figure>
  );
}

/** Signed contribution chart: bars grow right (raises risk) or left (lowers risk) from a zero line. */
export function DriverWaterfall({ drivers, compact }: { drivers: RiskDriver[]; compact?: boolean }) {
  if (!drivers.length) return <p className="text-[13px] text-ink-3">No driver stands out for this patient: every factor is close to the average patient.</p>;
  const max = Math.max(...drivers.map((d) => Math.abs(d.contribution)), 0.01);
  return (
    <div>
      <div className="mb-2 flex items-center justify-between text-[11px] text-ink-3">
        <span className="inline-flex items-center gap-1"><ArrowDown size={12} style={{ color: 'var(--down)' }} aria-hidden /> lowers risk</span>
        <span>contribution in log-odds versus the average patient</span>
        <span className="inline-flex items-center gap-1">raises risk <ArrowUp size={12} style={{ color: 'var(--up)' }} aria-hidden /></span>
      </div>
      <ol className="m-0 list-none space-y-0 p-0">
        {drivers.map((d) => {
          const up = d.direction === 'increases';
          const w = (Math.abs(d.contribution) / max) * 50;
          return (
            <li key={d.feature} className="group border-t border-line py-2.5 first:border-t-0">
              <div className="grid grid-cols-[minmax(0,1fr)_minmax(120px,1.1fr)_56px] items-center gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[13px] font-semibold text-ink">{d.label}</span>
                    {d.modifiable && <Badge tone="accent" icon={<Wrench size={10} aria-hidden />} title="The care team can act on this factor">modifiable</Badge>}
                  </div>
                  <div className="truncate text-[12px] text-ink-2">{d.value}</div>
                </div>
                <div className="relative h-5" aria-hidden>
                  <div className="absolute inset-y-0 left-1/2 w-px bg-line-strong" />
                  <div className="absolute top-1 h-3 transition-all duration-500"
                    style={{ width: `${w}%`, background: up ? 'var(--up)' : 'var(--down)', left: up ? '50%' : undefined, right: up ? undefined : '50%', borderRadius: up ? '0 4px 4px 0' : '4px 0 0 4px' }} />
                </div>
                <div className="num flex items-center justify-end gap-0.5 text-right text-[12.5px] font-semibold text-ink" title={`${d.contribution_pct.toFixed(1)}% of total contribution`}>
                  {up ? <ArrowUp size={12} style={{ color: 'var(--up)' }} aria-label="raises risk" /> : <ArrowDown size={12} style={{ color: 'var(--down)' }} aria-label="lowers risk" />}
                  {up ? '+' : '-'}{Math.abs(d.contribution).toFixed(2)}
                </div>
              </div>
              {!compact && <p className="mt-1 text-[12.5px] leading-snug text-ink-2">{d.explanation}</p>}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export function DriverChips({ drivers, max = 3 }: { drivers: DriverBrief[]; max?: number }) {
  if (!drivers.length) return <span className="text-[12px] text-ink-3">No dominant driver</span>;
  return (
    <div className="flex flex-wrap gap-1">
      {drivers.slice(0, max).map((d) => (
        <span key={d.feature} className="chip max-w-[210px]" title={`${d.label}: ${d.value} (${d.direction} risk, ${d.contribution_pct.toFixed(0)}% of contribution)`}>
          {d.direction === 'increases' ? <ArrowUp size={10} style={{ color: 'var(--up)' }} aria-label="raises risk" /> : <ArrowDown size={10} style={{ color: 'var(--down)' }} aria-label="lowers risk" />}
          <span className="truncate">{d.label}</span>
        </span>
      ))}
    </div>
  );
}

/* ---- State badges (always icon + text) ------------------------------------------ */
function StateBadge({ tone, icon, children }: { tone: Tone; icon: ReactNode; children: ReactNode }) {
  return <Badge tone={tone} icon={icon}>{children}</Badge>;
}
export function RiskReviewBadge({ status }: { status: RiskReviewStatus }) {
  const m: Record<RiskReviewStatus, [Tone, ReactNode, string]> = {
    not_required: ['neutral', <CircleDashed size={11} aria-hidden />, 'Review not required'],
    pending: ['warn', <Clock size={11} aria-hidden />, 'Flag awaiting clinician'],
    confirmed: ['good', <ShieldCheck size={11} aria-hidden />, 'Flag confirmed'],
    overridden: ['info', <Pencil size={11} aria-hidden />, 'Tier overridden'],
    dismissed: ['neutral', <CircleX size={11} aria-hidden />, 'Flag dismissed'],
  };
  const [tone, icon, label] = m[status];
  return <StateBadge tone={tone} icon={icon}>{label}</StateBadge>;
}
export function PlanStatusBadge({ status }: { status: PlanStatus | null }) {
  if (!status) return <Badge>No plan</Badge>;
  const m: Record<PlanStatus, [Tone, ReactNode, string]> = {
    draft: ['neutral', <CircleDashed size={11} aria-hidden />, 'AI draft'],
    pending_review: ['warn', <Clock size={11} aria-hidden />, 'Draft awaiting sign-off'],
    approved: ['good', <ShieldCheck size={11} aria-hidden />, 'Approved'],
    modified: ['good', <Pencil size={11} aria-hidden />, 'Approved with edits'],
    rejected: ['critical', <CircleX size={11} aria-hidden />, 'Rejected'],
    superseded: ['neutral', <CircleDashed size={11} aria-hidden />, 'Superseded'],
  };
  const [tone, icon, label] = m[status];
  return <StateBadge tone={tone} icon={icon}>{label}</StateBadge>;
}
export function SummaryStatusBadge({ status }: { status: SummaryStatus }) {
  const m: Record<SummaryStatus, [Tone, ReactNode, string]> = {
    draft: ['warn', <Clock size={11} aria-hidden />, 'Draft awaiting clinician'],
    approved: ['good', <ShieldCheck size={11} aria-hidden />, 'Approved for patient'],
    rejected: ['critical', <CircleX size={11} aria-hidden />, 'Rejected'],
    superseded: ['neutral', <CircleDashed size={11} aria-hidden />, 'Superseded'],
  };
  const [tone, icon, label] = m[status];
  return <StateBadge tone={tone} icon={icon}>{label}</StateBadge>;
}
export function InterventionStatusBadge({ status }: { status: InterventionStatus }) {
  const tone: Record<InterventionStatus, Tone> = { proposed: 'neutral', approved: 'accent', in_progress: 'info', completed: 'good', cancelled: 'neutral', rejected: 'critical' };
  return <Badge tone={tone[status]}>{humanize(status)}</Badge>;
}
export function PriorityBadge({ priority }: { priority: InterventionPriority }) {
  const tone: Record<InterventionPriority, Tone> = { urgent: 'critical', high: 'serious', routine: 'neutral' };
  return <Badge tone={tone[priority]}>{priority === 'urgent' && <TriangleAlert size={10} aria-hidden />}{humanize(priority)}</Badge>;
}
export function TaskStatusBadge({ status, overdue }: { status: TaskStatus; overdue?: boolean }) {
  if (overdue) return <Badge tone="critical" icon={<Clock size={11} aria-hidden />}>Overdue</Badge>;
  const tone: Record<TaskStatus, Tone> = { pending: 'neutral', in_progress: 'info', completed: 'good', missed: 'serious', cancelled: 'neutral' };
  return <Badge tone={tone[status]}>{humanize(status)}</Badge>;
}
