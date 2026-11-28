import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Activity, ClipboardCheck, Clock, HeartPulse, ListChecks, ShieldCheck, Target, Users, Wrench } from 'lucide-react';
import type { RiskTier } from '../types/api';
import { api } from '../lib/api';
import { TIERS, TIER_LABEL, fmtMonth, hours, num, pct } from '../lib/format';
import { useSession } from '../lib/session';
import { Avatar, Badge, Callout, Card, Meter, PageHeader, QueryView, Select, Skeleton, SkeletonRows, cx } from '../components/ui';
import { AXIS, Delta, GRID, KpiTile, Legend, Sparkline, tip } from '../components/charts';
import { tierColor } from '../components/risk';

const pp = (v: number) => `${(v * 100).toFixed(1)} pp`;

export default function Dashboard() {
  const nav = useNavigate();
  const { reference, user } = useSession();
  const [dept, setDept] = useState('');
  const d = dept || undefined;

  const kpis = useQuery({ queryKey: ['kpis', dept], queryFn: () => api.kpis(d) });
  const trends = useQuery({ queryKey: ['trends'], queryFn: () => api.trends(12) });
  const departments = useQuery({ queryKey: ['dash-departments'], queryFn: api.departments });
  const dist = useQuery({ queryKey: ['risk-dist', dept], queryFn: () => api.riskDistribution('active', d) });
  const drivers = useQuery({ queryKey: ['top-drivers', dept], queryFn: () => api.topDrivers(d, 8) });
  const effect = useQuery({ queryKey: ['effectiveness', dept], queryFn: () => api.interventionEffectiveness(d) });
  const workload = useQuery({ queryKey: ['workload'], queryFn: api.coordinatorWorkload });
  const reviews = useQuery({ queryKey: ['review-stats'], queryFn: api.reviewStats });

  const trendRows = useMemo(() => {
    if (!trends.data) return [];
    const dep = trends.data.by_department.find((x) => x.department === dept);
    const byPeriod = new Map(dep?.points.map((p) => [p.period, p]) ?? []);
    return trends.data.overall.map((p) => ({
      period: p.period, observed: p.rate, predicted: p.predicted_rate, discharges: p.discharges, readmissions: p.readmissions,
      department: byPeriod.get(p.period)?.rate ?? null, deptDischarges: byPeriod.get(p.period)?.discharges ?? null,
    }));
  }, [trends.data, dept]);
  const sparkByDept = useMemo(() => new Map(trends.data?.by_department.map((x) => [x.department, x.points.map((p) => p.rate)]) ?? []), [trends.data]);
  const deptOptions = (reference?.departments ?? []).map((x) => ({ value: x.name, label: x.name }));
  const k = kpis.data;

  return (
    <div>
      <PageHeader
        eyebrow="Command centre"
        title={<>Good to see you{user ? `, ${user.name.replace(/^Dr\.?\s+/, 'Dr. ').split(' ').slice(0, 2).join(' ')}` : ''}</>}
        description="Readmission performance from the historical cohort, and what needs attention across today's active patients."
        actions={<Select label="Filter by department" value={dept} onChange={setDept} options={deptOptions} placeholder="All departments" className="w-[220px]" />}
      />

      {kpis.isError ? <Card><QueryView query={kpis}>{() => null}</QueryView></Card> : (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {!k ? Array.from({ length: 8 }, (_, i) => <Skeleton key={i} style={{ height: 112 }} />) : (
            <>
              <KpiTile label="30-day readmission rate" icon={<HeartPulse size={15} aria-hidden />} value={pct(k.readmission_rate.value)}
                delta={<Delta delta={k.readmission_rate.delta_vs_prior} good={k.readmission_rate.good_direction} format={pp} />}
                sub={`Observed across ${num(k.historical_discharges)} historical discharges`} />
              <KpiTile label="High-risk patients now" icon={<Activity size={15} aria-hidden />} value={num(k.high_risk_active.value)} emphasis onClick={() => nav('/worklist?tier=high,critical')}
                delta={<Delta delta={k.high_risk_active.delta_vs_prior} good={k.high_risk_active.good_direction} format={(v) => num(v)} />}
                sub={`${num(k.critical_active)} critical · of ${num(k.active_patients)} active (${num(k.inpatients)} inpatient, ${num(k.in_followup_window)} in 30-day window)`} />
              <KpiTile label="Awaiting clinician review" icon={<ClipboardCheck size={15} aria-hidden />} value={num(k.pending_reviews.value)} onClick={() => nav('/review')}
                delta={<Delta delta={k.pending_reviews.delta_vs_prior} good={k.pending_reviews.good_direction} format={(v) => num(v)} />}
                sub="Risk flags, plans and summaries held as drafts" />
              <KpiTile label="Overdue follow-ups" icon={<Clock size={15} aria-hidden />} value={num(k.overdue_tasks.value)} onClick={() => nav('/followups?view=overdue')}
                delta={<Delta delta={k.overdue_tasks.delta_vs_prior} good={k.overdue_tasks.good_direction} format={(v) => num(v)} />}
                sub={`${num(k.open_tasks)} open tasks in total`} />
              <KpiTile label="Follow-up completion" icon={<ListChecks size={15} aria-hidden />} value={pct(k.followup_completion_rate, 0)} sub="Completed versus missed, last 30 days" />
              <KpiTile label="High-risk plan coverage" icon={<ShieldCheck size={15} aria-hidden />} value={pct(k.plan_coverage_high_risk, 0)} sub="High and critical patients with a clinician-approved plan" />
              <KpiTile label="Expected readmissions" icon={<Target size={15} aria-hidden />} value={num(k.expected_readmissions_active, 1)} sub={`Sum of predicted risk · mean ${pct(k.avg_risk_active)} per active patient`} />
              <KpiTile label="AI activity" icon={<Users size={15} aria-hidden />} value={num(k.agent_runs_total)} sub={`Care-team runs · ${num(k.reminders_sent_7d)} reminders sent in 7 days (simulated)`} onClick={() => nav('/agents')} />
            </>
          )}
        </div>
      )}

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card className="xl:col-span-2" title={dept ? `Readmission trend: ${dept} versus hospital` : 'Readmission trend'} subtitle="Observed 30-day readmission rate by discharge month, with the model's mean predicted rate"
          actions={<Legend items={[{ label: 'Hospital observed', color: 'var(--series-1)' }, ...(dept ? [{ label: `${dept} observed`, color: 'var(--series-2)' }] : []), { label: 'Hospital predicted', color: 'var(--series-neutral)', dashed: true }]} />}>
          <QueryView query={trends} skeleton={<Skeleton style={{ height: 280 }} />}>
            {(t) => (
              <>
                <div style={{ height: 280 }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={trendRows} margin={{ top: 8, right: 12, bottom: 0, left: -8 }}>
                      <CartesianGrid {...GRID} />
                      <XAxis dataKey="period" tickFormatter={fmtMonth} {...AXIS} />
                      <YAxis tickFormatter={(v: number) => `${(v * 100).toFixed(0)}%`} {...AXIS} axisLine={false} domain={[0, 'auto']} />
                      <Tooltip cursor={{ stroke: 'var(--line-strong)' }} content={tip({
                        fmt: (v) => pct(v), title: (l) => fmtMonth(String(l)),
                        extra: (row) => { const r = row as { discharges: number; readmissions: number }; return <div className="mt-1 border-t border-line pt-1 text-ink-3 num">{r.readmissions} of {r.discharges} discharges readmitted</div>; },
                      })} />
                      <Line isAnimationActive={false} type="monotone" dataKey="predicted" name="Hospital predicted" stroke="var(--series-neutral)" strokeWidth={2} strokeDasharray="5 4" dot={false} />
                      <Line isAnimationActive={false} type="monotone" dataKey="observed" name="Hospital observed" stroke="var(--series-1)" strokeWidth={2} dot={{ r: 3, strokeWidth: 0, fill: 'var(--series-1)' }} activeDot={{ r: 5 }} />
                      {dept && <Line isAnimationActive={false} type="monotone" dataKey="department" name={`${dept} observed`} stroke="var(--series-2)" strokeWidth={2} dot={{ r: 3, strokeWidth: 0, fill: 'var(--series-2)' }} connectNulls />}
                    </LineChart>
                  </ResponsiveContainer>
                </div>
                <p className="mt-2 text-[12px] text-ink-3">{t.note} Pick a department in the filter above, or a row below, to compare it with the hospital.</p>
              </>
            )}
          </QueryView>
        </Card>

        <Card title="Risk distribution" subtitle={`Active patients by predicted risk${dept ? ` in ${dept}` : ''}`}>
          <QueryView query={dist} skeleton={<Skeleton style={{ height: 280 }} />}>
            {(r) => r.total === 0 ? <p className="py-10 text-center text-[13px] text-ink-3">No active patients in this scope.</p> : (
              <>
                <div style={{ height: 150 }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={r.histogram.map((b) => ({ ...b, label: `${(b.bin_lower * 100).toFixed(0)}-${(b.bin_upper * 100).toFixed(0)}%` }))} margin={{ top: 4, right: 4, bottom: 0, left: -22 }} barCategoryGap={2}>
                      <CartesianGrid {...GRID} />
                      <XAxis dataKey="label" {...AXIS} interval="preserveStartEnd" minTickGap={24} />
                      <YAxis allowDecimals={false} {...AXIS} axisLine={false} />
                      <Tooltip cursor={{ fill: 'var(--surface-2)' }} content={tip({ title: (l, row) => `Risk ${String(l)} · ${TIER_LABEL[(row as { tier: RiskTier }).tier]} tier` })} />
                      <Bar isAnimationActive={false} dataKey="count" name="Patients" radius={[4, 4, 0, 0]} maxBarSize={22}>
                        {r.histogram.map((b, i) => <Cell key={i} fill={tierColor(b.tier)} />)}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
                <ul className="m-0 mt-3 list-none space-y-2 p-0">
                  {TIERS.map((t) => {
                    const row = r.by_tier.find((x) => x.tier === t);
                    return (
                      <li key={t}>
                        <Link to={`/worklist?tier=${t}`} className="group grid grid-cols-[84px_1fr_auto] items-center gap-3 rounded-md text-[12.5px]">
                          <span className="inline-flex items-center gap-1.5 font-semibold"><span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: tierColor(t) }} aria-hidden />{TIER_LABEL[t]}</span>
                          <Meter value={row?.share_pct ?? 0} color={tierColor(t)} label={`${TIER_LABEL[t]} share`} />
                          <span className="num text-ink-2 group-hover:text-ink"><b className="text-ink">{row?.count ?? 0}</b> · {(row?.share_pct ?? 0).toFixed(0)}% · avg {pct(row?.avg_probability ?? null, 0)}</span>
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              </>
            )}
          </QueryView>
        </Card>
      </div>

      <Card className="mt-4" title="Department comparison" subtitle="Historical outcomes beside today's operational load. Select a row to focus the dashboard on that department." flush>
        <QueryView query={departments} skeleton={<div className="px-5 pb-5"><SkeletonRows rows={6} /></div>}>
          {(rows) => (
            <div className="overflow-x-auto">
              <table className="table">
                <thead><tr>
                  <th>Department</th><th>12-month trend</th><th className="text-right">Readmission</th><th className="text-right">Predicted</th><th className="text-right">3-mo change</th>
                  <th className="text-right">Avg LOS</th><th className="text-right">Beds</th><th className="text-right">Active</th><th className="text-right">High risk</th><th className="text-right">To review</th><th className="text-right">Overdue</th>
                </tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.department} className={cx('row-hover cursor-pointer', dept === r.department && 'bg-accent-soft')} onClick={() => setDept(dept === r.department ? '' : r.department)}>
                      <td><button type="button" className="font-semibold text-ink hover:underline" aria-pressed={dept === r.department}>{r.department}</button><div className="text-[11.5px] text-ink-3 num">{num(r.discharges)} discharges</div></td>
                      <td><Sparkline values={sparkByDept.get(r.department) ?? []} label={`Monthly readmission rate trend for ${r.department}`} /></td>
                      <td className="num text-right font-semibold">{pct(r.readmission_rate)}</td>
                      <td className="num text-right text-ink-2">{pct(r.avg_predicted_risk)}</td>
                      <td className="text-right"><Delta delta={r.trend_delta} good="down" format={pp} /></td>
                      <td className="num text-right">{r.avg_length_of_stay.toFixed(1)} d</td>
                      <td className="num text-right text-ink-2">{r.beds}</td>
                      <td className="num text-right">{r.active_patients}</td>
                      <td className="num text-right">{r.high_risk_active}{r.critical_active > 0 && <span className="text-ink-3"> ({r.critical_active} crit)</span>}</td>
                      <td className="num text-right">{r.pending_reviews}</td>
                      <td className="num text-right">{r.overdue_tasks > 0 ? <Badge tone="critical">{r.overdue_tasks}</Badge> : 0}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </QueryView>
      </Card>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card title="What drives high risk" subtitle="Share of high and critical patients where the factor is a top-3 driver">
          <QueryView query={drivers}>
            {(rows) => rows.length === 0 ? <p className="py-8 text-center text-[13px] text-ink-3">No high-risk patients in this scope.</p> : (
              <ul className="m-0 list-none space-y-2.5 p-0">
                {rows.map((r) => (
                  <li key={r.feature}>
                    <div className="mb-1 flex items-center justify-between gap-2 text-[12.5px]">
                      <span className="inline-flex min-w-0 items-center gap-1.5"><span className="truncate font-semibold">{r.label}</span>{r.modifiable && <Wrench size={11} className="shrink-0 text-accent-text" aria-label="modifiable" />}</span>
                      <span className="num shrink-0 text-ink-2">{r.patients} pts · {r.share_pct.toFixed(0)}%</span>
                    </div>
                    <Meter value={r.share_pct} color="var(--series-1)" label={`${r.label} share`} />
                  </li>
                ))}
                <li className="pt-1 text-[11.5px] text-ink-3"><Wrench size={10} className="inline" aria-hidden /> marks factors the care team can act on.</li>
              </ul>
            )}
          </QueryView>
        </Card>

        <Card title="Review backlog" subtitle="Every high-risk flag and plan needs a clinician sign-off" actions={<Link to="/review" className="btn btn-secondary btn-sm">Open queue</Link>}>
          <QueryView query={reviews}>
            {(s) => (
              <div className="space-y-3">
                <div className="grid grid-cols-3 gap-2 text-center">
                  {[['Risk flags', s.pending_risk_flags], ['Plans', s.pending_plans], ['Summaries', s.pending_summaries]].map(([l, v]) => (
                    <div key={l} className="rounded-xl bg-surface-2 py-2.5"><div className="display num text-[24px] font-semibold leading-none">{v}</div><div className="mt-1 text-[11.5px] text-ink-3">{l}</div></div>
                  ))}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {TIERS.map((t) => <span key={t} className="chip num"><span className="h-2 w-2 rounded-sm" style={{ background: tierColor(t) }} aria-hidden />{TIER_LABEL[t]} {s.pending_by_tier[t] ?? 0}</span>)}
                </div>
                <dl className="m-0 grid grid-cols-2 gap-x-4 gap-y-1.5 text-[12.5px]">
                  <dt className="text-ink-3">Oldest waiting</dt><dd className="num m-0 text-right font-semibold">{hours(s.oldest_pending_hours)}</dd>
                  <dt className="text-ink-3">Median turnaround</dt><dd className="num m-0 text-right font-semibold">{hours(s.median_turnaround_hours)}</dd>
                  <dt className="text-ink-3">Reviewed today</dt><dd className="num m-0 text-right font-semibold">{s.reviewed_today}</dd>
                  <dt className="text-ink-3">Last 7 days</dt><dd className="num m-0 text-right font-semibold">{s.approved_7d} approved · {s.modified_7d} edited · {s.rejected_7d} rejected</dd>
                </dl>
              </div>
            )}
          </QueryView>
        </Card>

        <Card title="Coordinator workload" subtitle="Open follow-up work per coordinator">
          <QueryView query={workload}>
            {(rows) => {
              const max = Math.max(...rows.map((r) => r.open_minutes), 1);
              return rows.length === 0 ? <p className="py-8 text-center text-[13px] text-ink-3">No coordinators have assigned patients yet.</p> : (
                <ul className="m-0 list-none space-y-3 p-0">
                  {rows.map((r) => (
                    <li key={r.coordinator.id} className="grid grid-cols-[auto_1fr] items-center gap-x-2.5 gap-y-1">
                      <Avatar user={r.coordinator} />
                      <div className="flex items-center justify-between gap-2 text-[12.5px]">
                        <Link to={`/worklist?coordinator_id=${r.coordinator.id}`} className="truncate font-semibold hover:underline">{r.coordinator.name}</Link>
                        <span className="num shrink-0 text-ink-2">{r.assigned_patients} pts ({r.high_risk_patients} high) · {r.open_tasks} tasks{r.overdue_tasks > 0 && <> · <b style={{ color: 'var(--tier-critical-ink)' }}>{r.overdue_tasks} overdue</b></>}</span>
                      </div>
                      <span />
                      <div className="flex items-center gap-2"><Meter value={r.open_minutes} max={max} color="var(--series-3)" label={`${r.coordinator.name} open minutes`} /><span className="num w-14 shrink-0 text-right text-[11.5px] text-ink-3">{(r.open_minutes / 60).toFixed(1)} h</span></div>
                    </li>
                  ))}
                </ul>
              );
            }}
          </QueryView>
        </Card>
      </div>

      <Card className="mt-4" title="Intervention effectiveness" subtitle="How proposed interventions fare at review and in delivery, with the modelled readmissions avoided" flush>
        <QueryView query={effect} skeleton={<div className="px-5 pb-5"><SkeletonRows rows={5} /></div>}>
          {(e) => (
            <>
              <div className="px-5 pb-3"><Callout tone="warn" title="Read with care">{e.note} The risk reduction per intervention is a planning assumption, not a measured effect.</Callout></div>
              <div className="overflow-x-auto">
                <table className="table">
                  <thead><tr><th>Intervention</th><th className="text-right">Proposed</th><th className="text-right">Approved</th><th className="text-right">Completed</th><th>Completion</th><th className="text-right">Clinician kept</th>
                    <th className="text-right">Readmit with</th><th className="text-right">Readmit without</th><th className="text-right">Assumed RRR</th><th className="text-right">Est. avoided</th></tr></thead>
                  <tbody>
                    {e.rows.map((r) => (
                      <tr key={r.type}>
                        <td><div className="font-semibold">{r.label}</div><div className="text-[11.5px] text-ink-3">{r.category.replace('_', ' ')}</div></td>
                        <td className="num text-right">{r.proposed}</td><td className="num text-right">{r.approved}</td><td className="num text-right">{r.completed}</td>
                        <td className="min-w-[120px]"><div className="flex items-center gap-2"><Meter value={(r.completion_rate ?? 0) * 100} color="var(--series-3)" label={`${r.label} completion`} /><span className="num w-9 text-right text-[12px]">{pct(r.completion_rate, 0)}</span></div></td>
                        <td className="num text-right">{pct(r.clinician_acceptance_rate, 0)}</td>
                        <td className="num text-right">{pct(r.readmit_rate_with)}<span className="text-ink-3"> (n={r.n_with})</span></td>
                        <td className="num text-right">{pct(r.readmit_rate_without)}<span className="text-ink-3"> (n={r.n_without})</span></td>
                        <td className="num text-right text-ink-2">{pct(r.assumed_rrr, 0)}</td>
                        <td className="num text-right font-semibold">{r.estimated_readmissions_avoided.toFixed(1)}</td>
                      </tr>
                    ))}
                    {e.rows.length === 0 && <tr><td colSpan={10} className="py-8 text-center text-ink-3">No intervention records in this scope yet.</td></tr>}
                  </tbody>
                  {e.rows.length > 0 && (
                    <tfoot><tr className="font-semibold"><td className="px-3 py-2.5">Total</td><td className="num px-3 text-right">{e.totals.proposed}</td><td className="num px-3 text-right">{e.totals.approved}</td><td className="num px-3 text-right">{e.totals.completed}</td>
                      <td colSpan={5} /><td className="num px-3 text-right">{e.totals.estimated_readmissions_avoided.toFixed(1)}</td></tr></tfoot>
                  )}
                </table>
              </div>
            </>
          )}
        </QueryView>
      </Card>
    </div>
  );
}
