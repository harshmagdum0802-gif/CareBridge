import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { Search, UserPlus, Users } from 'lucide-react';
import type { Cohort, RiskTier } from '../types/api';
import { api } from '../lib/api';
import { TIERS, TIER_LABEL, fmtDate, humanize } from '../lib/format';
import { useSession } from '../lib/session';
import { Avatar, Badge, Button, Card, EmptyState, ErrorState, PageHeader, Pagination, Segmented, Select, SkeletonRows, cx, useDebounced } from '../components/ui';
import { TierBadge } from '../components/risk';

export default function Patients() {
  const nav = useNavigate();
  const { reference } = useSession();
  const [cohort, setCohort] = useState<Cohort | 'all'>('active');
  const [search, setSearch] = useState('');
  const [tier, setTier] = useState<RiskTier | ''>('');
  const [department, setDepartment] = useState('');
  const [status, setStatus] = useState('');
  const [sort, setSort] = useState('risk');
  const [page, setPage] = useState(1);
  const q = useDebounced(search.trim());
  const params = { q, cohort, tier, department, status, sort, order: sort === 'name' ? 'asc' : 'desc', page, page_size: 25 };
  const query = useQuery({ queryKey: ['patients', params], queryFn: () => api.patients(params), placeholderData: keepPreviousData });
  const reset = (fn: () => void) => { fn(); setPage(1); };
  const data = query.data;

  return (
    <div>
      <PageHeader eyebrow="Directory" title="Patients" description="Every scored encounter. The active cohort is today's inpatients and recent discharges; the historical cohort has known 30-day outcomes from the dataset."
        actions={<Button variant="primary" icon={<UserPlus size={14} aria-hidden />} onClick={() => nav('/ingest')}>Add patient</Button>} />
      <Card flush>
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
          <Segmented label="Cohort" value={cohort} onChange={(v) => reset(() => setCohort(v))} options={[{ value: 'active', label: 'Active' }, { value: 'historical', label: 'Historical' }, { value: 'all', label: 'All' }]} />
          <div className="relative min-w-[220px] flex-1">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
            <input className="input pl-8" placeholder="Search name, MRN or diagnosis" aria-label="Search patients" value={search} onChange={(e) => reset(() => setSearch(e.target.value))} />
          </div>
          <Select label="Risk tier" className="w-[140px]" value={tier} onChange={(v) => reset(() => setTier(v))} placeholder="Any tier" options={TIERS.map((t) => ({ value: t, label: TIER_LABEL[t] }))} />
          <Select label="Department" className="w-[180px]" value={department} onChange={(v) => reset(() => setDepartment(v))} placeholder="All departments" options={(reference?.departments ?? []).map((d) => ({ value: d.name, label: d.name }))} />
          <Select label="Status" className="w-[140px]" value={status} onChange={(v) => reset(() => setStatus(v))} placeholder="Any status" options={[{ value: 'inpatient', label: 'Inpatient' }, { value: 'discharged', label: 'Discharged' }]} />
          <Select label="Sort by" className="w-[160px]" value={sort} onChange={(v) => reset(() => setSort(v || 'risk'))} options={[{ value: 'risk', label: 'Highest risk' }, { value: 'name', label: 'Name' }, { value: 'admit_date', label: 'Admission date' }, { value: 'discharge_date', label: 'Discharge date' }, { value: 'department', label: 'Department' }]} />
        </div>
        {query.isError && !data ? <ErrorState error={query.error} onRetry={() => void query.refetch()} /> : !data ? <div className="p-4"><SkeletonRows rows={10} /></div> : data.items.length === 0 ? (
          <EmptyState icon={<Users size={22} aria-hidden />} title="No patients found" body="Try another cohort or clear the filters." />
        ) : (
          <div className={cx('overflow-x-auto transition-opacity', query.isFetching && 'opacity-60')}>
            <table className="table">
              <thead><tr><th>Patient</th><th>Department</th><th>Primary diagnosis</th><th>Stay</th><th>Risk</th><th>Outcome</th><th>Coordinator</th></tr></thead>
              <tbody>
                {data.items.map((p) => (
                  <tr key={p.encounter_id} className="row-hover cursor-pointer" onClick={() => nav(`/encounters/${p.encounter_id}`)}>
                    <td><Link to={`/encounters/${p.encounter_id}`} className="font-semibold hover:underline" onClick={(e) => e.stopPropagation()}>{p.name}</Link><div className="text-[12px] text-ink-2">{p.age} {p.gender} · {p.mrn}</div></td>
                    <td>{p.department}<div className="text-[11.5px] text-ink-3">{humanize(p.cohort)} cohort</div></td>
                    <td className="max-w-[260px]"><span className="line-clamp-2">{p.primary_diagnosis}</span>{p.primary_diagnosis_code && <span className="text-[11.5px] text-ink-3"> ICD-9 {p.primary_diagnosis_code}</span>}</td>
                    <td className="whitespace-nowrap"><Badge tone={p.status === 'inpatient' ? 'info' : 'neutral'}>{humanize(p.status)}</Badge>
                      <div className="mt-0.5 text-[11.5px] text-ink-3 num">{fmtDate(p.admit_date)} · {p.length_of_stay} d{p.discharge_date ? ` · out ${fmtDate(p.discharge_date)}` : ''}</div></td>
                    <td>{p.risk ? <TierBadge tier={p.risk.effective_tier} score={p.risk.risk_score} overridden={p.risk.tier !== p.risk.effective_tier} /> : <span className="text-ink-3">Not scored</span>}</td>
                    <td>{p.outcome === 'readmitted_30d' ? <Badge tone="critical">Readmitted in 30 d</Badge> : p.outcome === 'not_readmitted' ? <Badge tone="good">Not readmitted</Badge> : <Badge>In follow-up</Badge>}</td>
                    <td><span className="inline-flex items-center gap-1.5 text-[12.5px]"><Avatar user={p.coordinator} size={22} />{p.coordinator?.name ?? <span className="text-ink-3">Unassigned</span>}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && <div className="px-4 pb-3"><Pagination page={data.page} pages={data.pages} total={data.total} onPage={setPage} /></div>}
      </Card>
    </div>
  );
}
