import { useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, type Analytics as Data, type Breakdown, type Named } from '../lib/api'
import { ErrorBox, Loading, fmtDate, fmtDateTime } from '../components/ui'

// Single-hue chart colours (light UI). Bars = one series, so one colour; levels are ordered, so
// an ordinal blue ramp; "Unclear" / "Not stated" are neutral gray because they are missing data.
const BAR = '#2a78d6'
const LEVEL_COLOR: Record<string, string> = {
  Junior: '#86b6ef',
  Mid: '#2a78d6',
  Senior: '#104281',
  Unclear: '#d4d3ce',
}
const HEAT = ['#f3f7fd', '#cde2fb', '#9ec5f4', '#6da7ec', '#3987e5', '#256abf', '#184f95', '#0d366b']
const UNKNOWN = new Set(['Unclear', 'Not stated', 'Other / unclear from title'])

const iso = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const daysAgo = (n: number) => {
  const d = new Date()
  d.setDate(d.getDate() - n)
  return iso(d)
}
const fmt = (n: number) => n.toLocaleString()
const pct = (n: number, of: number) => (of ? `${((100 * n) / of).toFixed(1)}%` : '—')

const PRESETS = [
  { label: 'Last 7 days', days: 7 },
  { label: '30 days', days: 30 },
  { label: '90 days', days: 90 },
  { label: '1 year', days: 365 },
]

// ---------------------------------------------------------------- hover tooltip

type Tip = { x: number; y: number; text: string } | null

function useTip() {
  const [tip, setTip] = useState<Tip>(null)
  const bind = (text: string) => ({
    onMouseMove: (e: React.MouseEvent) => setTip({ x: e.clientX, y: e.clientY, text }),
    onMouseLeave: () => setTip(null),
  })
  const node = tip && (
    <div
      role="tooltip"
      className="pointer-events-none fixed z-50 max-w-xs rounded bg-gray-900 px-2 py-1 text-xs text-white shadow"
      style={{ left: tip.x + 12, top: tip.y + 12 }}
    >
      {tip.text}
    </div>
  )
  return { bind, node }
}

// ---------------------------------------------------------------- building blocks

function Section({ n, title, note, children }: { n: string; title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-lg border bg-white p-4">
      <h2 className="flex items-baseline gap-2 text-base font-semibold">
        <span className="text-xs font-normal text-gray-400">{n}</span>
        {title}
      </h2>
      {note && <p className="mt-1 max-w-3xl text-xs text-gray-500">{note}</p>}
      <div className="mt-3">{children}</div>
    </section>
  )
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-lg border bg-white px-4 py-3">
      <div className="text-xs uppercase tracking-wide text-gray-500">{label}</div>
      <div className="text-2xl font-semibold tabular-nums">{value}</div>
      {sub && <div className="text-xs text-gray-500">{sub}</div>}
    </div>
  )
}

/** Horizontal bars: label | bar | value. One series, one colour; missing-data rows in gray. */
function Bars({
  rows,
  total,
  tip,
  link,
  extra,
}: {
  rows: Named[]
  total: number
  tip: ReturnType<typeof useTip>['bind']
  link?: (name: string) => string
  extra?: (r: Named) => ReactNode
}) {
  const max = Math.max(1, ...rows.map((r) => r.jobs))
  return (
    <table className="w-full text-sm">
      <tbody>
        {rows.map((r) => (
          <tr key={r.name} className="group">
            <td className="w-0 min-w-[7rem] py-0.5 pr-3 text-gray-700 sm:whitespace-nowrap">
              {link ? (
                <Link to={link(r.name)} className="hover:text-blue-700 hover:underline">
                  {r.name}
                </Link>
              ) : (
                r.name
              )}
            </td>
            <td className="py-0.5" {...tip(`${r.name}: ${fmt(r.jobs)} jobs (${pct(r.jobs, total)})`)}>
              <div className="flex h-4 items-center">
                <div
                  className="h-3 rounded-r group-hover:opacity-80"
                  style={{
                    width: `${(100 * r.jobs) / max}%`,
                    minWidth: r.jobs ? 2 : 0,
                    background: UNKNOWN.has(r.name) ? '#d4d3ce' : BAR,
                  }}
                />
              </div>
            </td>
            <td className="w-0 whitespace-nowrap py-0.5 pl-3 text-right tabular-nums text-gray-700">
              {fmt(r.jobs)} <span className="text-xs text-gray-400">{pct(r.jobs, total)}</span>
            </td>
            {extra && <td className="w-0 whitespace-nowrap py-0.5 pl-3 text-right text-xs text-gray-500">{extra(r)}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Legend({ items }: { items: [string, string][] }) {
  return (
    <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-600">
      {items.map(([name, color]) => (
        <span key={name} className="inline-flex items-center gap-1.5">
          <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: color }} />
          {name}
        </span>
      ))}
    </div>
  )
}

/** 100% stacked bar per row, segments separated by a 2px surface gap. */
function Stacked({ rows, keys, tip }: { rows: Breakdown[]; keys: string[]; tip: ReturnType<typeof useTip>['bind'] }) {
  return (
    <table className="w-full text-sm">
      <tbody>
        {rows.map((r) => (
          <tr key={r.name}>
            <td className="w-0 min-w-[7rem] py-0.5 pr-3 text-gray-700 sm:whitespace-nowrap">{r.name}</td>
            <td className="py-0.5">
              <div className="flex h-3.5 gap-[2px]">
                {keys.map((k) =>
                  r.counts[k] ? (
                    <div
                      key={k}
                      className="h-full first:rounded-l last:rounded-r hover:opacity-80"
                      style={{ flexGrow: r.counts[k], flexBasis: 0, background: LEVEL_COLOR[k] }}
                      {...tip(`${r.name} · ${k}: ${fmt(r.counts[k])} (${pct(r.counts[k], r.total)})`)}
                    />
                  ) : null,
                )}
              </div>
            </td>
            <td className="w-0 whitespace-nowrap py-0.5 pl-3 text-right tabular-nums text-xs text-gray-500">{fmt(r.total)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** Category x age heatmap: each cell is its share of the row (darker = larger share). */
function Heatmap({ rows, cols, tip }: { rows: Breakdown[]; cols: string[]; tip: ReturnType<typeof useTip>['bind'] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-separate border-spacing-[2px] text-xs">
        <thead>
          <tr>
            <th />
            {cols.map((c) => (
              <th key={c} className="px-1 pb-1 text-center font-normal text-gray-500">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.name}>
              <td className="min-w-[7rem] pr-2 text-gray-700 sm:whitespace-nowrap">{r.name}</td>
              {cols.map((c) => {
                const n = r.counts[c] ?? 0
                const share = r.total ? n / r.total : 0
                const missing = c === 'Not stated'
                const step = Math.min(HEAT.length - 1, Math.round(share * (HEAT.length - 1) * 1.6))
                const bg = missing ? (n ? '#ecebe7' : '#f8f8f6') : HEAT[n ? Math.max(1, step) : 0]
                return (
                  <td
                    key={c}
                    className="min-w-[64px] rounded px-1 py-1 text-center tabular-nums"
                    style={{ background: bg, color: !missing && step >= 4 ? 'white' : '#3a3a38' }}
                    {...tip(`${r.name} · ${c}: ${fmt(n)} jobs (${pct(n, r.total)} of the row)`)}
                  >
                    {n ? `${Math.round(share * 100)}%` : '·'}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Postings by month: vertical columns on one axis (counts). */
function Months({ rows, tip }: { rows: Named[]; tip: ReturnType<typeof useTip>['bind'] }) {
  // the last 24 months shown individually; anything older is one "earlier" total (stated below)
  const recent = rows.slice(-24)
  const earlier = rows.slice(0, -24).reduce((a, r) => a + r.jobs, 0)
  const max = Math.max(1, ...recent.map((r) => r.jobs))
  const label = (m: string) => {
    const [y, mo] = m.split('-').map(Number)
    return new Date(y, mo - 1, 1).toLocaleDateString(undefined, { month: 'short', year: '2-digit' })
  }
  if (!recent.length) return <p className="text-sm text-gray-500">No dated postings in this scope.</p>
  return (
    <div>
      <div className="flex h-40 items-end gap-[2px] border-b border-gray-200">
        {recent.map((r) => (
          <div key={r.name} className="flex h-full flex-1 flex-col justify-end" {...tip(`${label(r.name)}: ${fmt(r.jobs)} jobs`)}>
            <div className="rounded-t hover:opacity-80" style={{ height: `${(100 * r.jobs) / max}%`, minHeight: 2, background: BAR }} />
          </div>
        ))}
      </div>
      <div className="mt-1 flex gap-[2px] text-[10px] text-gray-500">
        {recent.map((r, i) => (
          <div key={r.name} className="flex-1 text-center">
            {i % Math.ceil(recent.length / 8) === 0 || i === recent.length - 1 ? label(r.name) : ''}
          </div>
        ))}
      </div>
      {earlier > 0 && <p className="mt-1 text-xs text-gray-500">{fmt(earlier)} older postings (before {label(recent[0].name)}) not shown.</p>}
    </div>
  )
}

// ---------------------------------------------------------------- page

export default function Analytics() {
  // Filters live in state and are mirrored to the URL (shareable). useSearchParams' value can be
  // stale right after setSearchParams in this app (see the Jobs page), so it is only written here.
  const [, setSp] = useSearchParams()
  const [f, setF] = useState<Record<string, string>>(() =>
    Object.fromEntries(new URLSearchParams(window.location.search)),
  )
  const country = f.country || 'India'
  const from = f.from ?? ''
  const to = f.to ?? ''
  const excludeTop = Number(f.exclude_top ?? 0)
  const [openStatus, setOpenStatus] = useState<string | null>(null)
  const tip = useTip()

  const set = (patch: Record<string, string>) => {
    const next = { ...f, ...patch }
    for (const k of Object.keys(next)) if (next[k] === '') delete next[k]
    setF(next)
    setSp(new URLSearchParams(next), { replace: true })
  }

  const params = new URLSearchParams({ country: country === 'all' ? '' : country })
  if (from) params.set('posted_from', from)
  if (to) params.set('posted_to', to)
  if (excludeTop) params.set('exclude_top', String(excludeTop))

  // Always fresh: recomputed by the backend from the current database on every load / refresh.
  const q = useQuery({
    queryKey: ['analytics', params.toString()],
    queryFn: () => api<Data>(`/analytics?${params}`),
    staleTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: true,
    placeholderData: keepPreviousData,
  })

  const activePreset = PRESETS.find((p) => from === daysAgo(p.days) && !to)
  const input = 'rounded border px-2 py-1 text-sm'
  const chip = (on: boolean) =>
    `rounded border px-2.5 py-1 text-sm ${on ? 'border-blue-600 bg-blue-50 text-blue-800' : 'bg-white text-gray-700 hover:bg-gray-50'}`

  const filters = (
    <div className="flex flex-wrap items-end gap-3 rounded-lg border bg-white p-3">
      <label className="text-xs text-gray-500">
        Posted from
        <input type="date" className={`${input} block`} value={from} max={to || undefined} onChange={(e) => set({ from: e.target.value })} />
      </label>
      <label className="text-xs text-gray-500">
        Posted to
        <input type="date" className={`${input} block`} value={to} min={from || undefined} onChange={(e) => set({ to: e.target.value })} />
      </label>
      <div className="flex flex-wrap gap-1.5">
        {PRESETS.map((p) => (
          <button key={p.days} className={chip(activePreset?.days === p.days)} onClick={() => set({ from: daysAgo(p.days), to: '' })}>
            {p.label}
          </button>
        ))}
        <button className={chip(!from && !to)} onClick={() => set({ from: '', to: '' })}>
          Any date
        </button>
      </div>
      <label className="text-xs text-gray-500">
        Country
        <select className={`${input} block`} value={country} onChange={(e) => set({ country: e.target.value === 'India' ? '' : e.target.value })}>
          <option value="India">India</option>
          <option value="all">All countries</option>
        </select>
      </label>
      <div className="flex gap-1.5">
        <button className={chip(!excludeTop)} onClick={() => set({ exclude_top: '' })}>
          All companies
        </button>
        <button className={chip(excludeTop === 5)} onClick={() => set({ exclude_top: '5' })}>
          Without top 5
        </button>
      </div>
      <button
        className="ml-auto rounded border bg-white px-3 py-1 text-sm hover:bg-gray-50 disabled:opacity-50"
        onClick={() => q.refetch()}
        disabled={q.isFetching}
      >
        {q.isFetching ? 'Refreshing…' : '↻ Refresh'}
      </button>
    </div>
  )

  if (q.isLoading) return <div className="mx-auto max-w-6xl space-y-4 p-4">{filters}<Loading label="Computing analytics…" /></div>
  if (q.error) return <div className="mx-auto max-w-6xl space-y-4 p-4">{filters}<ErrorBox error={q.error} /></div>
  const d = q.data!
  const scope = `${d.country ?? 'all countries'}${d.posted_from || d.posted_to ? `, posted ${d.posted_from ? fmtDate(d.posted_from) : 'any time'} – ${d.posted_to ? fmtDate(d.posted_to) : 'today'}` : ''}`
  const jobsLink = (company: string) => {
    const p = new URLSearchParams({ company })
    if (d.country) p.set('country', d.country)
    return `/?${p}`
  }
  const ageCols = d.age.map((a) => a.name)

  return (
    <div className={`mx-auto max-w-6xl space-y-4 p-4 ${q.isFetching ? 'opacity-70 transition-opacity' : ''}`}>
      {tip.node}
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h1 className="text-lg font-semibold">Analytics</h1>
        <p className="text-xs text-gray-500">
          Computed {fmtDateTime(d.generated_at)} from the live database · last scrape {fmtDateTime(d.data_as_of)}
        </p>
      </div>
      {filters}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Active jobs" value={fmt(d.jobs)} sub={scope} />
        <Stat label="Companies hiring" value={fmt(d.companies_with_jobs)} sub="with at least one job in scope" />
        <Stat label="With a posting date" value={pct(d.jobs_dated, d.jobs)} sub={`${fmt(d.jobs_dated)} jobs; the rest are not stated`} />
        <Stat
          label={d.posted_from || d.posted_to ? 'Left out: no date' : 'Undated jobs'}
          value={fmt(d.posted_from || d.posted_to ? d.undated_excluded : d.jobs - d.jobs_dated)}
          sub={d.posted_from || d.posted_to ? 'a date range can only include dated jobs' : 'shown as “not stated”, never estimated'}
        />
      </div>
      {d.excluded_companies.length > 0 && (
        <p className="text-xs text-gray-500">Left out as the 5 largest in this scope: {d.excluded_companies.join(', ')}.</p>
      )}

      <Section n="01" title="Company coverage" note="Scrape status of all 500 companies. This counts companies, so it doesn't change with the filters. Click a status to see its companies.">
        <div className="flex flex-wrap gap-2">
          {d.coverage.map((c) => (
            <button key={c.status} className={chip(openStatus === c.status)} onClick={() => setOpenStatus(openStatus === c.status ? null : c.status)}>
              {c.status.replaceAll('_', ' ').toLowerCase()} <span className="font-semibold tabular-nums">{c.companies.length}</span>
            </button>
          ))}
        </div>
        {openStatus && (
          <p className="mt-3 text-sm leading-relaxed text-gray-700">
            {d.coverage.find((c) => c.status === openStatus)?.companies.join(' · ')}
          </p>
        )}
      </Section>

      <Section
        n="02"
        title="Jobs by skill category"
        note="Grouped by the skill set the work needs, not the job title: the rules check the title first, then the department. Titles with no skill words stay unclear."
      >
        <Bars rows={d.categories} total={d.jobs} tip={tip.bind} />
      </Section>

      <Section
        n="03"
        title={`Company concentration (top ${d.concentration.length})`}
        note="Jobs per company; the right column is the running share of all jobs in scope. Click a company to open its jobs."
      >
        <Bars
          rows={d.concentration.map((c) => ({ name: c.company, jobs: c.jobs }))}
          total={d.jobs}
          tip={tip.bind}
          link={jobsLink}
          extra={(r) => `cum. ${d.concentration.find((c) => c.company === r.name)?.cum_pct}%`}
        />
        {d.concentration_rest > 0 && (
          <p className="mt-2 text-xs text-gray-500">
            {fmt(d.concentration_rest)} more jobs ({pct(d.concentration_rest, d.jobs)}) at {fmt(d.companies_with_jobs - d.concentration.length)} other companies.
          </p>
        )}
      </Section>

      <Section
        n="04"
        title="Seniority"
        note="Evidence in order: an intern/trainee title; then the job's experience field (under 2 yrs junior, 2–5 mid, 6+ senior); then title words (Senior, Lead, Manager… / Associate, Executive, Junior… / II, Consultant, Specialist); then years stated in the description. With none of these, the job is unclear."
      >
        <div className="grid gap-6 lg:grid-cols-2 [&>*]:min-w-0">
          <div>
            <h3 className="mb-1 text-sm font-medium">Level</h3>
            <Bars rows={d.levels} total={d.jobs} tip={tip.bind} />
            <h3 className="mb-1 mt-4 text-sm font-medium">How each level was decided</h3>
            <Bars rows={d.level_basis.map((b) => ({ ...b, name: b.name === 'none' ? 'Unclear' : b.name }))} total={d.jobs} tip={tip.bind} />
          </div>
          <div>
            <h3 className="mb-1 text-sm font-medium">Level by category</h3>
            <Legend items={Object.entries(LEVEL_COLOR)} />
            <Stacked rows={d.level_by_category} keys={Object.keys(LEVEL_COLOR)} tip={tip.bind} />
          </div>
        </div>
      </Section>

      <Section
        n="05"
        title="Posted date"
        note={`Age is measured from the posting date the company published, as of ${fmtDate(d.as_of_date)}. Jobs with no published date stay “not stated” and are never estimated.`}
      >
        <div className="grid gap-6 lg:grid-cols-2 [&>*]:min-w-0">
          <div>
            <h3 className="mb-1 text-sm font-medium">Age of postings</h3>
            <Bars rows={d.age} total={d.jobs} tip={tip.bind} />
            {d.undated_by_company.length > 0 && (
              <>
                <h3 className="mb-1 mt-4 text-sm font-medium">Most undated jobs</h3>
                <Bars rows={d.undated_by_company} total={d.jobs - d.jobs_dated} tip={tip.bind} link={jobsLink} />
              </>
            )}
          </div>
          <div>
            <h3 className="mb-1 text-sm font-medium">Postings by month published</h3>
            <Months rows={d.by_month} tip={tip.bind} />
          </div>
        </div>
        <h3 className="mb-1 mt-6 text-sm font-medium">Age by category (share of each row; darker = larger share)</h3>
        <Heatmap rows={d.age_by_category} cols={ageCols} tip={tip.bind} />
      </Section>
    </div>
  )
}
