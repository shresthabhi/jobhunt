import { useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import {
  api,
  TRANSITIONS,
  VERDICTS,
  type CompanyHealth,
  type HealthDay,
  type Pct,
  type ScrapeStatus,
  type ScrapeHealth as Data,
  type Transition,
  type Verdict,
} from '../lib/api'
import { ErrorBox, Loading, fmtDateTime } from '../components/ui'

// Status colours are reserved for state (good / serious / critical); "recovered" is the one
// positive change, so it gets the series blue; first-ever attempts are light / neutral.
const C = {
  ok: '#0ca30c',
  blocked: '#ec835a',
  failed: '#d03b3b',
  recovered: '#2a78d6',
  newOk: '#86b6ef',
  neutral: '#d4d3ce',
  grid: '#e1e0d9',
}
const T_META: Record<Transition, { label: string; color: string; help: string }> = {
  stayed_ok: { label: 'Stayed OK', color: C.ok, help: 'OK on its previous day and OK again' },
  recovered: { label: 'Recovered', color: C.recovered, help: 'failed on its previous day, OK now' },
  new_ok: { label: 'New · OK', color: C.newOk, help: 'first attempt ever, OK' },
  new_failed: { label: 'New · failed', color: C.neutral, help: 'first attempt ever, failed' },
  regressed: { label: 'Regressed', color: C.failed, help: 'OK on its previous day, failed now' },
  still_failing: { label: 'Still failing', color: C.blocked, help: 'failed on its previous day and again' },
}
const V_META: Record<Verdict, { label: string; help: string; tone: string }> = {
  regressed: { label: 'Regressed', help: 'was OK, latest attempt failed', tone: 'text-rose-700' },
  flaky: { label: 'Flaky', help: 'flipped OK/failed 2+ times', tone: 'text-amber-700' },
  recovered: { label: 'Recovered', help: 'was failing, latest attempt OK', tone: 'text-blue-700' },
  new: { label: 'New', help: 'only one attempted day so far', tone: 'text-gray-700' },
  still_failing: { label: 'Still failing', help: 'failed on every attempted day', tone: 'text-orange-700' },
  healthy: { label: 'Healthy', help: 'OK on every attempted day', tone: 'text-green-700' },
}

const fmt = (n: number) => n.toLocaleString()
const pctOf = (n: number, of: number) => (of ? `${Math.round((100 * n) / of)}%` : '—')
function dur(s: number | null | undefined): string {
  if (s == null) return '—'
  if (s < 10) return `${s.toFixed(1)}s`
  if (s < 90) return `${Math.round(s)}s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, '0')}s`
  return `${Math.floor(s / 3600)}h ${String(Math.round((s % 3600) / 60)).padStart(2, '0')}m`
}
const dayLabel = (d: string, opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short' }) => {
  const [y, m, day] = d.split('-').map(Number)
  return new Date(y, m - 1, day).toLocaleDateString(undefined, opts)
}
const weekday = (d: string) => dayLabel(d, { weekday: 'short' })

// ---------------------------------------------------------------- tooltip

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
      className="pointer-events-none fixed z-50 max-w-sm whitespace-pre-line rounded bg-gray-900 px-2 py-1 text-xs text-white shadow"
      style={{ left: Math.min(tip.x + 12, window.innerWidth - 300), top: tip.y + 12 }}
    >
      {tip.text}
    </div>
  )
  return { bind, node }
}
type Bind = ReturnType<typeof useTip>['bind']

// ---------------------------------------------------------------- building blocks

function Section({ title, note, right, children }: { title: string; note?: ReactNode; right?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-lg border bg-white p-4">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 className="text-base font-semibold">{title}</h2>
        {right && <div className="ml-auto">{right}</div>}
      </div>
      {note && <p className="mt-1 max-w-3xl text-xs text-gray-500">{note}</p>}
      <div className="mt-3">{children}</div>
    </section>
  )
}

function Delta({ now, prev, goodWhenUp }: { now: number; prev: number | undefined; goodWhenUp: boolean | null }) {
  if (prev === undefined) return null
  const d = now - prev
  if (d === 0) return <span className="text-gray-400">same as previous day</span>
  const good = goodWhenUp === null ? null : d > 0 === goodWhenUp
  const cls = good === null ? 'text-gray-500' : good ? 'text-green-700' : 'text-rose-700'
  return (
    <span className={cls}>
      {d > 0 ? '▲' : '▼'} {fmt(Math.abs(d))} vs previous day
    </span>
  )
}

function Stat({ label, value, sub, dot }: { label: string; value: string; sub?: ReactNode; dot?: string }) {
  return (
    <div className="rounded-lg border bg-white px-4 py-3">
      <div className="flex items-center gap-1.5 text-xs uppercase tracking-wide text-gray-500">
        {dot && <span className="inline-block h-2 w-2 rounded-full" style={{ background: dot }} />}
        {label}
      </div>
      <div className="text-2xl font-semibold tabular-nums">{value}</div>
      {sub && <div className="text-xs">{sub}</div>}
    </div>
  )
}

function Legend({ items }: { items: { label: string; color: string; help?: string }[] }) {
  return (
    <div className="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-600">
      {items.map((i) => (
        <span key={i.label} className="inline-flex items-center gap-1.5" title={i.help}>
          <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: i.color }} />
          {i.label}
        </span>
      ))}
    </div>
  )
}

function Toggle<T extends string | number>({ value, options, onChange }: { value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return (
    <div className="inline-flex overflow-hidden rounded border text-xs">
      {options.map(([v, label]) => (
        <button
          key={String(v)}
          onClick={() => onChange(v)}
          className={`px-2.5 py-1 ${v === value ? 'bg-blue-600 text-white' : 'bg-white text-gray-700 hover:bg-gray-50'}`}
        >
          {label}
        </button>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------- daily transitions chart

/** One stacked column per day: every company attempted that day, split by what happened to it. */
function TransitionColumns({ days, tip }: { days: HealthDay[]; tip: Bind }) {
  const max = Math.max(1, ...days.map((d) => d.attempted))
  const H = 180
  return (
    <div className="overflow-x-auto">
      <div className="flex min-w-fit items-end gap-1.5 border-b pb-0" style={{ borderColor: '#c3c2b7' }}>
        {days.map((d) => (
          <div key={d.date} className="flex w-11 shrink-0 flex-col items-center sm:flex-1 sm:w-auto">
            <span className="mb-1 text-[11px] tabular-nums text-gray-600">{d.attempted ? fmt(d.attempted) : ''}</span>
            <div className="flex w-full max-w-[44px] flex-col-reverse gap-[2px]" style={{ height: (H * d.attempted) / max }}>
              {TRANSITIONS.map((t) => {
                const n = d.transitions[t]
                if (!n) return null
                return (
                  <div
                    key={t}
                    className="w-full first:rounded-b-[2px] last:rounded-t-[4px] hover:opacity-80"
                    style={{ flexGrow: n, flexBasis: 0, minHeight: 2, background: T_META[t].color }}
                    {...tip(`${dayLabel(d.date)} · ${T_META[t].label}: ${fmt(n)} of ${fmt(d.attempted)} (${pctOf(n, d.attempted)})\n${T_META[t].help}`)}
                  />
                )
              })}
            </div>
          </div>
        ))}
      </div>
      <div className="flex min-w-fit gap-1.5 pt-1">
        {days.map((d) => (
          <div key={d.date} className="w-11 shrink-0 text-center text-[11px] leading-tight text-gray-500 sm:flex-1 sm:w-auto">
            {weekday(d.date)}
            <br />
            {dayLabel(d.date)}
          </div>
        ))}
      </div>
    </div>
  )
}

function DailyTable({ days }: { days: HealthDay[] }) {
  const rows = [...days].reverse().filter((d) => d.attempted)
  const th = 'px-2 py-1 text-right font-normal'
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] text-sm tabular-nums">
        <thead className="text-xs text-gray-500">
          <tr className="border-b">
            <th className="px-2 py-1 text-left font-normal">Day</th>
            <th className={th}>Runs</th>
            <th className={th}>Tried</th>
            <th className={th}>OK</th>
            <th className={th}>Failed</th>
            <th className={th}>Success</th>
            <th className={th}>New cos</th>
            {TRANSITIONS.map((t) => (
              <th key={t} className={th} title={T_META[t].help}>
                {T_META[t].label}
              </th>
            ))}
            <th className={th}>New jobs</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((d) => (
            <tr key={d.date} className="border-b last:border-0">
              <td className="whitespace-nowrap px-2 py-1 text-gray-700">
                {weekday(d.date)} {dayLabel(d.date)}
              </td>
              <td className="px-2 py-1 text-right text-gray-500">{d.runs}</td>
              <td className="px-2 py-1 text-right">{fmt(d.attempted)}</td>
              <td className="px-2 py-1 text-right">{fmt(d.ok)}</td>
              <td className="px-2 py-1 text-right" title={`${d.blocked} blocked (robots.txt / bot protection)`}>
                {fmt(d.failed)}
              </td>
              <td className="px-2 py-1 text-right">{pctOf(d.ok, d.attempted)}</td>
              <td className="px-2 py-1 text-right">{fmt(d.new_companies)}</td>
              {TRANSITIONS.map((t) => (
                <td
                  key={t}
                  className={`px-2 py-1 text-right ${t === 'regressed' && d.transitions[t] ? 'font-semibold text-rose-700' : ''}`}
                >
                  {d.transitions[t] ? fmt(d.transitions[t]) : <span className="text-gray-300">0</span>}
                </td>
              ))}
              <td className="px-2 py-1 text-right text-gray-600">{fmt(d.jobs_new)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// ---------------------------------------------------------------- duration percentiles

const PCTS = ['p50', 'p80', 'p90', 'p95', 'p99'] as const

/** Log-scale strip: a line from p50 to max, ticks at p80/p90/p95/p99, a dot at p50. */
function PctStrip({ p, color, lo, hi, tip, label }: { p: Pct; color: string; lo: number; hi: number; tip: Bind; label: string }) {
  if (!p.n || p.p50 == null) return <div className="h-4" />
  const x = (v: number) => `${(100 * (Math.log10(Math.max(v, lo)) - Math.log10(lo))) / (Math.log10(hi) - Math.log10(lo))}%`
  const text = `${label} (n=${p.n})\np50 ${dur(p.p50)} · p80 ${dur(p.p80)} · p90 ${dur(p.p90)} · p95 ${dur(p.p95)} · p99 ${dur(p.p99)} · max ${dur(p.max)}\nmean ${dur(p.mean)}`
  return (
    <div className="relative h-4" {...tip(text)}>
      <div className="absolute top-1/2 h-[2px] -translate-y-1/2 rounded" style={{ left: x(p.p50), right: `calc(100% - ${x(p.max!)})`, background: color, opacity: 0.35 }} />
      {(['p80', 'p90', 'p95', 'p99'] as const).map((k) => (
        <div key={k} className="absolute top-1/2 h-3 w-[2px] -translate-y-1/2 rounded" style={{ left: x(p[k]!), background: color }} />
      ))}
      <div className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-white" style={{ left: x(p.p50), background: color }} />
    </div>
  )
}

function DurationTable({ days, tip }: { days: HealthDay[]; tip: Bind }) {
  const rows = [...days].reverse().filter((d) => d.attempted)
  const all = rows.flatMap((d) => [d.duration_ok, d.duration_failed]).filter((p) => p.n)
  if (!all.length)
    return <p className="text-sm text-gray-500">No durations recorded in this range yet.</p>
  const lo = Math.max(0.1, Math.min(...all.map((p) => p.p50!)))
  const hi = Math.max(lo * 10, ...all.map((p) => p.max!))
  const TICKS: [number, string][] = [[1, '1s'], [10, '10s'], [60, '1m'], [600, '10m'], [3600, '1h'], [36000, '10h']]
  const ticks = TICKS.filter(([t]) => t >= lo && t <= hi)
  const pos = (v: number) => `${(100 * (Math.log10(v) - Math.log10(lo))) / (Math.log10(hi) - Math.log10(lo))}%`
  const cell = 'whitespace-nowrap px-2 py-1 text-right'
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[820px] text-sm tabular-nums">
        <thead className="text-xs text-gray-500">
          <tr className="border-b">
            <th className="px-2 py-1 text-left font-normal">Day</th>
            <th className="px-2 py-1 text-left font-normal">Cohort</th>
            <th className={`${cell} font-normal`}>n</th>
            <th className={`${cell} font-normal`}>mean</th>
            {PCTS.map((k) => (
              <th key={k} className={`${cell} font-normal`}>
                {k}
              </th>
            ))}
            <th className={`${cell} font-normal`}>max</th>
            <th className="w-[34%] px-3 py-1 font-normal">
              <div className="relative h-4">
                {ticks.map(([t, label]) => (
                  <span key={t} className="absolute -translate-x-1/2 text-[10px]" style={{ left: pos(t) }}>
                    {label}
                  </span>
                ))}
              </div>
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((d) =>
            (
              [
                ['OK', d.duration_ok, C.ok],
                ['Failed', d.duration_failed, C.failed],
              ] as const
            ).map(([label, p, color], i) => (
              <tr key={`${d.date}-${label}`} className={i === 1 ? 'border-b last:border-0' : ''}>
                <td className="whitespace-nowrap px-2 py-0.5 text-gray-700">
                  {i === 0 ? (
                    <>
                      {weekday(d.date)} {dayLabel(d.date)}
                      {d.duration_unknown > 0 && (
                        <span className="ml-1 text-xs text-gray-400" title="These attempts have no recorded time">
                          ({d.duration_unknown} untimed)
                        </span>
                      )}
                    </>
                  ) : null}
                </td>
                <td className="px-2 py-0.5">
                  <span className="inline-flex items-center gap-1.5 text-gray-700">
                    <span className="inline-block h-2 w-2 rounded-full" style={{ background: color }} />
                    {label}
                  </span>
                </td>
                <td className={`${cell} py-0.5 text-gray-500`}>{p.n || '—'}</td>
                <td className={`${cell} py-0.5`}>{dur(p.mean)}</td>
                {PCTS.map((k) => (
                  <td key={k} className={`${cell} py-0.5`}>
                    {dur(p[k])}
                  </td>
                ))}
                <td className={`${cell} py-0.5`}>{dur(p.max)}</td>
                <td className="relative px-3 py-0.5">
                  {ticks.map(([t]) => (
                    <div key={t} className="absolute inset-y-0 w-px" style={{ left: `calc(0.75rem + (100% - 1.5rem) * ${(Math.log10(t) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo))})`, background: C.grid }} />
                  ))}
                  <PctStrip p={p} color={color} lo={lo} hi={hi} tip={tip} label={`${dayLabel(d.date)} · ${label}`} />
                </td>
              </tr>
            )),
          )}
        </tbody>
      </table>
    </div>
  )
}

// ---------------------------------------------------------------- per-company verdicts

function StatusSquare({ cell, day, tip }: { cell: CompanyHealth['history'][number]; day: string; tip: Bind }) {
  if (!cell)
    return <span className="inline-block h-3.5 w-3.5 rounded-[3px] border border-dashed border-gray-300" {...tip(`${dayLabel(day)}: not attempted`)} />
  const color = cell.status === 'OK' ? C.ok : cell.status === 'BLOCKED' ? C.blocked : C.failed
  const text = `${dayLabel(day)}: ${cell.status}` +
    (cell.jobs != null ? ` · ${fmt(cell.jobs)} jobs` : '') +
    (cell.duration_s != null ? ` · ${dur(cell.duration_s)}` : '') +
    (cell.attempts > 1 ? `\n${cell.attempts} attempts that day; showing the last` : '')
  return <span className="inline-block h-3.5 w-3.5 rounded-[3px]" style={{ background: color }} {...tip(text)} />
}

function CompanyTable({ rows, winDays, tip }: { rows: CompanyHealth[]; winDays: string[]; tip: Bind }) {
  if (!rows.length) return <p className="py-4 text-sm text-gray-500">No companies in this group.</p>
  const th = 'px-2 py-1 font-normal'
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[900px] text-sm">
        <thead className="text-xs text-gray-500">
          <tr className="border-b text-left">
            <th className={th}>Company</th>
            <th className={th}>Verdict</th>
            <th className={th}>
              <div className="flex gap-[3px]">
                {winDays.map((d) => (
                  <span key={d} className="w-3.5 text-center text-[10px]">
                    {weekday(d)[0]}
                  </span>
                ))}
              </div>
            </th>
            <th className={`${th} text-right`}>Streak</th>
            <th className={`${th} text-right`}>Jobs (latest / median)</th>
            <th className={`${th} text-right`}>Time (latest / median)</th>
            <th className={th}>Latest error</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.id} className="border-b align-top last:border-0">
              <td className="px-2 py-1.5">
                <div className="font-medium text-gray-900">{c.name}</div>
                <div className="text-xs text-gray-500">
                  {c.adapter ?? '—'}
                  {c.flags.includes('added') && <span title={`first attempted ${dayLabel(c.first_attempt)}`}> · added {dayLabel(c.first_attempt)}</span>}
                </div>
              </td>
              <td className={`whitespace-nowrap px-2 py-1.5 ${V_META[c.category].tone}`} title={V_META[c.category].help}>
                {V_META[c.category].label}
                {c.baseline_status && (
                  <div className="text-xs text-gray-400">before: {c.baseline_status}</div>
                )}
              </td>
              <td className="px-2 py-1.5">
                <div className="flex gap-[3px]">
                  {c.history.map((cell, i) => (
                    <StatusSquare key={winDays[i]} cell={cell} day={winDays[i]} tip={tip} />
                  ))}
                </div>
              </td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums text-gray-700">
                {c.streak_days}d {c.streak_status === 'OK' ? 'OK' : 'failing'}
              </td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums">
                {c.flags.includes('jobs_drop') && (
                  <span className="mr-1 rounded bg-amber-100 px-1 text-xs text-amber-800" title="OK, but returned under half its recent median: possibly a silent failure">
                    ⚠ drop
                  </span>
                )}
                {c.latest_jobs != null ? fmt(c.latest_jobs) : '—'}
                <span className="text-gray-400"> / {c.median_jobs != null ? fmt(c.median_jobs) : '—'}</span>
              </td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums">
                {c.flags.includes('slow') && (
                  <span className="mr-1 rounded bg-amber-100 px-1 text-xs text-amber-800" title="Over 2x its recent median time">
                    ⚠ slow
                  </span>
                )}
                {dur(c.latest_duration_s)}
                <span className="text-gray-400"> / {dur(c.median_duration_s)}</span>
              </td>
              <td className="max-w-[22rem] px-2 py-1.5 text-xs text-gray-600">
                {c.latest_error ? (
                  <span className="line-clamp-2" {...tip(c.latest_error)}>
                    {c.latest_error}
                  </span>
                ) : (
                  <span className="text-gray-300">—</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// ---------------------------------------------------------------- page

type Tab = Verdict | 'attention' | 'all' | 'not_tried'

export default function ScrapeHealth() {
  const [params, setParams] = useSearchParams()
  const days = Number(params.get('days') ?? 14)
  const full = params.get('full') === '1'
  const [tab, setTab] = useState<Tab>('attention')
  const [q, setQ] = useState('')
  const { bind: tip, node: tipNode } = useTip()
  const set = (k: string, v: string | null) => {
    const p = new URLSearchParams(window.location.search)
    if (v === null) p.delete(k)
    else p.set(k, v)
    setParams(p, { replace: true })
  }

  const { data, error, isLoading, isFetching } = useQuery({
    queryKey: ['scrape-health', days, full],
    queryFn: () => api<Data>(`/analytics/scrape?days=${days}&window=7${full ? '&full_runs_only=true' : ''}`),
    placeholderData: keepPreviousData,
  })
  const { data: status } = useQuery({
    queryKey: ['scrape-status'],
    queryFn: () => api<ScrapeStatus>('/scrape'),
    refetchInterval: 15000,
  })
  if (isLoading) return <Loading />
  if (error) return <ErrorBox error={error} />
  const d = data!

  const active = d.days.filter((x) => x.attempted)
  const latest = active.at(-1)
  const prev = active.at(-2)
  const winDays = d.days.slice(-d.window_days).map((x) => x.date)
  const week = d.days.slice(-7)
  const added7 = week.reduce((s, x) => s + x.new_companies, 0)

  const attention = d.companies.filter(
    (c) => c.category === 'regressed' || c.category === 'flaky' || c.flags.some((f) => f === 'jobs_drop' || f === 'slow'),
  )
  const needle = q.trim().toLowerCase()
  const shown = (
    tab === ('attention') ? attention : tab === 'all' ? d.companies : tab === 'not_tried' ? [] : d.companies.filter((c) => c.category === tab)
  ).filter((c) => !needle || c.name.toLowerCase().includes(needle) || (c.adapter ?? '').includes(needle))
  const tabs: [Tab, string, number][] = [
    ['attention', 'Needs attention', attention.length],
    ...VERDICTS.map((v) => [v, V_META[v].label, d.categories[v]] as [Tab, string, number]),
    ['all', 'All', d.companies.length],
    ['not_tried', 'Not tried this week', d.not_in_window.length],
  ]

  return (
    <div className="mx-auto max-w-7xl space-y-4 p-4">
      {tipNode}
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <h1 className="text-xl font-semibold">Scrape health</h1>
          <p className="text-xs text-gray-500">
            Days in {d.timezone} (the schedule timezone), by the day each run started. A company counts once per day, with its last result.
            {isFetching && ' · refreshing…'}
          </p>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Toggle
            value={full ? 'full' : 'all'}
            options={[
              ['all', 'All runs'],
              ['full', 'Full runs only'],
            ]}
            onChange={(v) => set('full', v === 'full' ? '1' : null)}
          />
          <Toggle
            value={days}
            options={[
              [7, '7 days'],
              [14, '14 days'],
              [30, '30 days'],
            ]}
            onChange={(v) => set('days', v === 14 ? null : String(v))}
          />
        </div>
      </div>

      {status?.running && (
        <p className="rounded border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-900">
          A scrape is running{status.run ? ` (run ${status.run.id}, started ${fmtDateTime(status.run.started_at)})` : ''}. Its companies are added here when it finishes.
        </p>
      )}
      {latest ? (
        <>
          <p className="text-sm text-gray-600">
            Latest day with runs: <span className="font-medium text-gray-900">{weekday(latest.date)} {dayLabel(latest.date)}</span>
            {prev && <> · compared with {weekday(prev.date)} {dayLabel(prev.date)}</>}
          </p>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <Stat label="Companies tried" value={fmt(latest.attempted)} sub={<Delta now={latest.attempted} prev={prev?.attempted} goodWhenUp={null} />} />
            <Stat
              label="Success rate"
              value={pctOf(latest.ok, latest.attempted)}
              sub={<span className="text-gray-500">{fmt(latest.ok)} OK · {fmt(latest.failed)} failed ({latest.blocked} blocked)</span>}
            />
            <Stat label="Regressed" dot={C.failed} value={fmt(latest.transitions.regressed)} sub={<span className="text-gray-500">were OK, failed this day</span>} />
            <Stat label="Recovered" dot={C.recovered} value={fmt(latest.transitions.recovered)} sub={<span className="text-gray-500">were failing, OK this day</span>} />
            <Stat
              label="New companies"
              value={fmt(latest.new_companies)}
              sub={<span className="text-gray-500">{fmt(added7)} in the last 7 days</span>}
            />
            <Stat
              label="Time per company (OK)"
              value={dur(latest.duration_ok.p50)}
              sub={
                <span className="text-gray-500">
                  median · p95 {dur(latest.duration_ok.p95)}
                  {latest.duration_ok.n === 0 && latest.duration_unknown > 0 && ' (untimed: from log)'}
                </span>
              }
            />
          </div>
        </>
      ) : (
        <p className="rounded-lg border bg-white p-4 text-sm text-gray-600">No scrape runs in this range.</p>
      )}

      <Section
        title="What happened to each company, day by day"
        note="Every company attempted that day, compared with its previous attempted day. Green and blue are good news; red is a working scraper that broke."
      >
        <Legend items={TRANSITIONS.map((t) => ({ label: T_META[t].label, color: T_META[t].color, help: T_META[t].help }))} />
        <TransitionColumns days={d.days} tip={tip} />
        <details className="mt-4">
          <summary className="cursor-pointer text-xs text-blue-700">Table view</summary>
          <div className="mt-2">
            <DailyTable days={d.days} />
          </div>
        </details>
      </Section>

      <Section
        title="Time to scrape one company"
        note="Wall time per company (fetch, normalise, wait for the database lock, save), split into OK and failed cohorts. Percentiles are nearest-rank, so each is a real observed time; with fewer than 100 companies p99 is the slowest one. Reruns within an hour hit the HTTP cache and look fast; use 'Full runs only' for like-for-like days."
      >
        <DurationTable days={d.days} tip={tip} />
      </Section>

      <Section
        title="Company verdicts · last 7 days"
        note={
          <>
            Each company's attempted days in the window, compared with its last attempted day before it. {fmt(d.with_adapter)} companies have an adapter ({fmt(d.paused)} paused);{' '}
            {fmt(d.companies.length)} were tried this week. "Needs attention" = regressed, flaky, or an OK run that returned under half its usual jobs or took over twice as long.
          </>
        }
        right={
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Filter company or adapter"
            className="w-52 rounded border px-2 py-1 text-sm"
          />
        }
      >
        <div className="mb-3 flex flex-wrap gap-1.5">
          {tabs.map(([t, label, n]) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={`rounded-full border px-2.5 py-0.5 text-xs ${tab === t ? 'border-blue-600 bg-blue-600 text-white' : 'bg-white text-gray-700 hover:bg-gray-50'}`}
              title={t in V_META ? V_META[t as Verdict].help : undefined}
            >
              {label} <span className="tabular-nums opacity-75">{n}</span>
            </button>
          ))}
        </div>
        {tab === 'not_tried' ? (
          <NotTried rows={d.not_in_window} needle={needle} />
        ) : (
          <>
            <div className="mb-2 flex flex-wrap gap-x-4 text-xs text-gray-600">
              {[
                ['OK', C.ok],
                ['Failed', C.failed],
                ['Blocked', C.blocked],
              ].map(([l, c]) => (
                <span key={l} className="inline-flex items-center gap-1.5">
                  <span className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: c }} />
                  {l}
                </span>
              ))}
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-[3px] border border-dashed border-gray-300" />
                Not attempted
              </span>
            </div>
            <CompanyTable rows={shown} winDays={winDays} tip={tip} />
          </>
        )}
      </Section>
      <Section
        title="Open jobs without a description"
        note="These can't be matched on requirements. Paused companies are not scraped for now and are left out of matching; docs/improvement/missing-descriptions.md has the reasons."
      >
        <MissingText rows={d.missing_text} />
      </Section>
      <p className="text-xs text-gray-400">Generated {fmtDateTime(d.generated_at)}</p>
    </div>
  )
}

function MissingText({ rows }: { rows: Data['missing_text'] }) {
  if (!rows.length) return <p className="py-4 text-sm text-gray-500">Every open job has a description.</p>
  const total = rows.reduce((s, r) => s + r.without_text, 0)
  return (
    <>
      <p className="mb-2 text-sm text-gray-600">
        {fmt(total)} jobs at {fmt(rows.length)} companies
      </p>
      <div className="max-h-96 overflow-y-auto">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-white text-xs text-gray-500">
            <tr className="border-b text-left">
              <th className="px-2 py-1 font-normal">Company</th>
              <th className="px-2 py-1 text-right font-normal">Without description</th>
              <th className="px-2 py-1 text-right font-normal">Open jobs</th>
              <th className="px-2 py-1 font-normal">Paused</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className="border-b last:border-0">
                <td className="px-2 py-1">{r.name}</td>
                <td className="px-2 py-1 text-right tabular-nums">
                  {fmt(r.without_text)} ({pctOf(r.without_text, r.open_jobs)})
                </td>
                <td className="px-2 py-1 text-right tabular-nums text-gray-600">{fmt(r.open_jobs)}</td>
                <td className="px-2 py-1 text-gray-600">{r.paused ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

function NotTried({ rows, needle }: { rows: Data['not_in_window']; needle: string }) {
  const shown = rows.filter((r) => !needle || r.name.toLowerCase().includes(needle) || r.adapter.includes(needle))
  if (!shown.length) return <p className="py-4 text-sm text-gray-500">Every company with an adapter was tried this week.</p>
  return (
    <table className="w-full text-sm">
      <thead className="text-xs text-gray-500">
        <tr className="border-b text-left">
          <th className="px-2 py-1 font-normal">Company</th>
          <th className="px-2 py-1 font-normal">Adapter</th>
          <th className="px-2 py-1 font-normal">Last attempt</th>
        </tr>
      </thead>
      <tbody>
        {shown.map((r) => (
          <tr key={r.id} className="border-b last:border-0">
            <td className="px-2 py-1">{r.name}</td>
            <td className="px-2 py-1 text-gray-600">{r.adapter}</td>
            <td className="px-2 py-1 text-gray-600">{r.last_attempt ? `${dayLabel(r.last_attempt)} · ${r.last_status}` : 'never'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
