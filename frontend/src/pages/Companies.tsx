import { Fragment, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  api,
  send,
  type Company,
  type CompanyDetail,
  type RunDetail,
  type Run,
  type Schedule,
  type ScrapeStatus,
} from '../lib/api'
import { ErrorBox, Loading, fmtDateTime } from '../components/ui'

const STATUS_STYLE: Record<string, string> = {
  OK: 'bg-emerald-100 text-emerald-800',
  NEEDS_BROWSER: 'bg-amber-100 text-amber-800',
  BLOCKED: 'bg-rose-100 text-rose-800',
  FAILED: 'bg-rose-50 text-rose-700',
  NO_CAREERS_PAGE: 'bg-gray-100 text-gray-700',
  EXTERNAL_BOARD_ONLY: 'bg-gray-100 text-gray-700',
}

export default function Companies() {
  const qc = useQueryClient()
  const companies = useQuery({ queryKey: ['companies'], queryFn: () => api<Company[]>('/companies') })
  const status = useQuery({
    queryKey: ['scrape-status'],
    queryFn: () => api<ScrapeStatus>('/scrape'),
    refetchInterval: (q) => (q.state.data?.running ? 3000 : 30000),
  })
  const running = status.data?.running ?? false
  const [message, setMessage] = useState<string | null>(null)

  const start = useMutation({
    mutationFn: (body: { companies?: string[]; adapters?: string[] }) => send<ScrapeStatus>('POST', '/scrape', body),
    onSuccess: (s) => {
      qc.setQueryData(['scrape-status'], s)
      setMessage('Scrape started. This page refreshes when it finishes.')
    },
    onError: (e) => setMessage(e instanceof Error ? e.message : String(e)),
  })

  // when a run finishes, refresh everything it may have changed
  const [wasRunning, setWasRunning] = useState(false)
  if (wasRunning !== running) {
    setWasRunning(running)
    if (wasRunning && !running) {
      for (const k of ['companies', 'runs', 'jobs', 'facets', 'health']) qc.invalidateQueries({ queryKey: [k] })
      setMessage('Scrape finished.')
    }
  }

  const [q, setQ] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [adapter, setAdapter] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const data = useMemo(() => companies.data ?? [], [companies.data])

  const counts = useMemo(() => {
    const c: Record<string, number> = {}
    for (const x of data) c[x.status ?? 'unknown'] = (c[x.status ?? 'unknown'] ?? 0) + 1
    return c
  }, [data])
  const adapters = useMemo(
    () => [...new Set(data.map((c) => c.adapter_tag).filter(Boolean))].sort() as string[],
    [data],
  )
  const rows = data.filter(
    (c) =>
      (!q || c.name.toLowerCase().includes(q.toLowerCase()) || (c.sector ?? '').toLowerCase().includes(q.toLowerCase())) &&
      (!statusFilter || c.status === statusFilter) &&
      (!adapter || c.adapter_tag === adapter),
  )
  const activeJobs = data.reduce((n, c) => n + (c.active_jobs ?? 0), 0)
  const withJobs = data.filter((c) => (c.active_jobs ?? 0) > 0).length

  if (companies.isLoading) return <Loading />
  if (companies.error) return <ErrorBox error={companies.error} />

  return (
    <div className="mx-auto max-w-7xl p-4">
      <div className="flex flex-wrap items-baseline gap-3">
        <h1 className="text-xl font-semibold">Companies</h1>
        <span className="text-sm text-gray-600">
          {activeJobs.toLocaleString()} active jobs from {withJobs} of {data.length} companies
        </span>
      </div>

      <ScrapeBar
        status={status.data}
        message={message}
        busy={start.isPending}
        onRunAll={() => {
          if (window.confirm('Scrape all companies now? A full run takes a few hours.')) start.mutate({})
        }}
        onRunAdapter={adapter ? () => start.mutate({ adapters: [adapter] }) : undefined}
        adapter={adapter}
      />

      <div className="mt-4 flex flex-wrap gap-2 text-sm">
        {Object.entries(counts)
          .sort((a, b) => b[1] - a[1])
          .map(([k, v]) => (
            <button
              key={k}
              onClick={() => setStatusFilter(statusFilter === k ? '' : k)}
              className={`rounded px-2 py-1 ${STATUS_STYLE[k] ?? 'bg-gray-100'} ${statusFilter === k ? 'ring-2 ring-blue-500' : ''}`}
            >
              {k} {v}
            </button>
          ))}
      </div>
      <div className="mt-3 flex flex-wrap gap-2 text-sm">
        <input
          className="rounded border px-2 py-1"
          placeholder="Search company or sector"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <select className="rounded border px-2 py-1" value={adapter} onChange={(e) => setAdapter(e.target.value)} aria-label="Adapter">
          <option value="">All adapters</option>
          {adapters.map((a) => (
            <option key={a}>{a}</option>
          ))}
        </select>
        <span className="self-center text-gray-500">{rows.length} shown</span>
      </div>

      <div className="mt-3 overflow-x-auto rounded border bg-white">
        <table className="w-full text-left text-sm">
          <thead className="border-b bg-gray-50 text-xs uppercase tracking-wide text-gray-500">
            <tr>
              <th className="px-3 py-2">Company</th>
              <th className="pr-3">Platform / adapter</th>
              <th className="pr-3">Status</th>
              <th className="pr-3 text-right">Active jobs</th>
              <th className="pr-3">Last success</th>
              <th className="pr-3">Error / note</th>
              <th className="pr-3" />
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <Fragment key={c.id}>
                <tr className="border-b align-top hover:bg-gray-50">
                  <td className="px-3 py-2">
                    <button className="text-left font-medium hover:underline" onClick={() => setOpen(open === c.id ? null : c.id)}>
                      {c.name}
                    </button>
                    <div className="text-xs text-gray-500">{c.sector}</div>
                  </td>
                  <td className="pr-3 py-2">
                    <div>{c.detected_platform ?? '—'}</div>
                    <div className="font-mono text-xs text-gray-500">{c.adapter_tag ?? 'no adapter'}</div>
                  </td>
                  <td className="pr-3 py-2">
                    <span className={`rounded px-1.5 py-0.5 text-xs ${STATUS_STYLE[c.status ?? ''] ?? 'bg-gray-100'}`}>
                      {c.status ?? '—'}
                    </span>
                  </td>
                  <td className="pr-3 py-2 text-right tabular-nums">
                    {c.active_jobs ? (
                      <Link className="text-blue-700 hover:underline" to={`/?company=${encodeURIComponent(c.name)}`}>
                        {c.active_jobs.toLocaleString()}
                      </Link>
                    ) : (
                      <span className="text-gray-400">0</span>
                    )}
                  </td>
                  <td className="pr-3 py-2 whitespace-nowrap text-xs">{fmtDateTime(c.last_success_at)}</td>
                  <td className="max-w-xs pr-3 py-2 text-xs text-gray-600">
                    <span className="line-clamp-2">{c.error ?? c.last_note ?? c.correction ?? ''}</span>
                  </td>
                  <td className="pr-3 py-2">
                    <button
                      className="whitespace-nowrap rounded border px-2 py-0.5 text-xs disabled:opacity-40"
                      disabled={!c.adapter_tag || running || start.isPending}
                      title={!c.adapter_tag ? 'No adapter for this company yet' : running ? 'A scrape is running' : 'Scrape this company now'}
                      onClick={() => start.mutate({ companies: [c.name] })}
                    >
                      Re-run
                    </button>
                  </td>
                </tr>
                {open === c.id && (
                  <tr className="border-b bg-gray-50">
                    <td colSpan={7} className="px-3 py-3">
                      <CompanyPanel id={c.id} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>

      <Runs />
    </div>
  )
}

function ScrapeBar({
  status,
  message,
  busy,
  onRunAll,
  onRunAdapter,
  adapter,
}: {
  status: ScrapeStatus | undefined
  message: string | null
  busy: boolean
  onRunAll: () => void
  onRunAdapter?: () => void
  adapter: string
}) {
  const schedule = useQuery({ queryKey: ['schedule'], queryFn: () => api<Schedule>('/schedule') })
  const running = status?.running ?? false
  return (
    <div className="mt-3 flex flex-wrap items-center gap-3 rounded border bg-white px-3 py-2 text-sm">
      {running ? (
        <span className="flex items-center gap-2 text-amber-800">
          <span className="h-2 w-2 animate-pulse rounded-full bg-amber-500" aria-hidden />
          Scrape running{status?.run ? ` (run ${status.run.id}, ${status.run.scope ?? 'all companies'})` : ''} since{' '}
          {fmtDateTime(status?.started_at ?? null)}
          <Link to="/scrape" className="font-medium text-blue-700 hover:underline">
            View live progress →
          </Link>
        </span>
      ) : (
        <span className="text-gray-600">No scrape running.</span>
      )}
      <span className="text-gray-500">
        {schedule.data?.enabled
          ? `Scrape queue ${schedule.data.window_start}–${schedule.data.window_end} ${
              schedule.data.timezone ?? ''
            } · ${schedule.data.due_now} companies left today (~${Math.round(schedule.data.due_minutes)} min; ${
              schedule.data.lanes.fast ?? 0
            } fast, ${schedule.data.lanes.slow ?? 0} slow, run side by side)${
              Object.keys(schedule.data.skipped).length
                ? ` · held back: ${Object.entries(schedule.data.skipped)
                    .map(([k, n]) => `${n} ${k}`)
                    .join(', ')}`
                : ''
            }${schedule.data.next_run_at ? ` · next ${new Date(schedule.data.next_run_at).toLocaleString()}` : ''}`
          : 'Scheduled scraping is off (JOBHUNT_SCHEDULER_ENABLED)'}
      </span>
      <span className="ml-auto flex gap-2">
        {onRunAdapter && (
          <button className="rounded border px-2 py-1 disabled:opacity-40" disabled={running || busy} onClick={onRunAdapter}>
            Re-run all {adapter}
          </button>
        )}
        <button className="rounded bg-gray-900 px-2 py-1 text-white disabled:opacity-40" disabled={running || busy} onClick={onRunAll}>
          Scrape all now
        </button>
      </span>
      {message && <p className="w-full text-xs text-gray-700" role="status">{message}</p>}
    </div>
  )
}

function CompanyPanel({ id }: { id: number }) {
  const { data, error } = useQuery({ queryKey: ['company', id], queryFn: () => api<CompanyDetail>(`/companies/${id}`) })
  if (error) return <ErrorBox error={error} />
  if (!data) return <p className="text-xs text-gray-500">Loading…</p>
  const link = (u: string | null) =>
    u ? (
      <a href={u} target="_blank" rel="noreferrer noopener" className="break-all text-blue-700 hover:underline">
        {u}
      </a>
    ) : (
      '—'
    )
  return (
    <div className="grid gap-3 text-xs md:grid-cols-2">
      <dl className="space-y-1">
        <div><dt className="inline text-gray-500">Careers page: </dt><dd className="inline">{link(data.careers_url)}</dd></div>
        <div><dt className="inline text-gray-500">API endpoint: </dt><dd className="inline">{link(data.api_endpoint)}</dd></div>
        <div><dt className="inline text-gray-500">Platform in CSV: </dt><dd className="inline">{data.csv_platform ?? '—'}</dd></div>
        {data.correction && <div><dt className="inline text-gray-500">Correction vs CSV: </dt><dd className="inline">{data.correction}</dd></div>}
        {data.evidence && <div><dt className="inline text-gray-500">Evidence: </dt><dd className="inline">{data.evidence}</dd></div>}
        {data.last_note && <div><dt className="inline text-gray-500">Last run note: </dt><dd className="inline">{data.last_note}</dd></div>}
        <div><dt className="inline text-gray-500">Last run: </dt><dd className="inline">{fmtDateTime(data.last_run_at)}</dd></div>
      </dl>
      <div>
        <div className="font-semibold text-gray-600">Recent errors</div>
        {data.recent_errors.length ? (
          <ul className="mt-1 space-y-1">
            {data.recent_errors.map((e) => (
              <li key={e.id}>
                <span className="text-gray-500">{fmtDateTime(e.created_at)} · run {e.run_id}:</span> {e.error}
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-gray-500">None recorded.</p>
        )}
      </div>
    </div>
  )
}

function Runs() {
  const runs = useQuery({ queryKey: ['runs'], queryFn: () => api<Run[]>('/runs?limit=15') })
  const [open, setOpen] = useState<number | null>(null)
  return (
    <section className="mt-6">
      <h2 className="text-lg font-semibold">Recent runs</h2>
      {runs.error && <ErrorBox error={runs.error} />}
      <div className="mt-2 overflow-x-auto rounded border bg-white">
        <table className="w-full text-left text-sm">
          <thead className="border-b bg-gray-50 text-xs uppercase tracking-wide text-gray-500">
            <tr>
              <th className="px-3 py-2">Run</th>
              <th className="pr-3">Started</th>
              <th className="pr-3">Trigger / scope</th>
              <th className="pr-3">Status</th>
              <th className="pr-3 text-right">OK / failed</th>
              <th className="pr-3 text-right">Seen</th>
              <th className="pr-3 text-right">New</th>
              <th className="pr-3 text-right">Updated</th>
              <th className="pr-3 text-right">Closed</th>
            </tr>
          </thead>
          <tbody>
            {(runs.data ?? []).map((r) => (
              <Fragment key={r.id}>
                <tr className="border-b hover:bg-gray-50">
                  <td className="px-3 py-1.5">
                    <button className="text-blue-700 hover:underline" onClick={() => setOpen(open === r.id ? null : r.id)}>
                      #{r.id}
                    </button>
                  </td>
                  <td className="pr-3 whitespace-nowrap text-xs">{fmtDateTime(r.started_at)}</td>
                  <td className="max-w-xs pr-3 text-xs">
                    <span className="line-clamp-1" title={r.scope ?? 'all companies'}>
                      {r.trigger} · {r.scope ?? 'all'}
                    </span>
                  </td>
                  <td className="pr-3 text-xs">{r.status}</td>
                  <td className="pr-3 text-right tabular-nums">
                    {r.companies_ok} / <span className={r.companies_failed ? 'text-rose-700' : ''}>{r.companies_failed}</span>
                  </td>
                  <td className="pr-3 text-right tabular-nums">{r.jobs_seen.toLocaleString()}</td>
                  <td className="pr-3 text-right tabular-nums">
                    {r.jobs_new ? (
                      <Link className="text-blue-700 hover:underline" to={`/?run_id=${r.id}&include_closed=true`}>
                        {r.jobs_new.toLocaleString()}
                      </Link>
                    ) : (
                      0
                    )}
                  </td>
                  <td className="pr-3 text-right tabular-nums">{r.jobs_updated.toLocaleString()}</td>
                  <td className="pr-3 text-right tabular-nums">{r.jobs_closed.toLocaleString()}</td>
                </tr>
                {open === r.id && (
                  <tr className="border-b bg-gray-50">
                    <td colSpan={9} className="px-3 py-2">
                      <RunErrors id={r.id} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function RunErrors({ id }: { id: number }) {
  const { data } = useQuery({ queryKey: ['run', id], queryFn: () => api<RunDetail>(`/runs/${id}`) })
  if (!data) return <p className="text-xs text-gray-500">Loading…</p>
  if (!data.errors.length) return <p className="text-xs text-gray-500">No errors in this run.</p>
  return (
    <ul className="max-h-72 space-y-1 overflow-y-auto text-xs">
      {data.errors.map((e) => (
        <li key={e.id}>
          <b>{e.company_name ?? 'run'}</b>: {e.error}
          {e.url && <span className="ml-1 break-all text-gray-500">({e.url})</span>}
        </li>
      ))}
    </ul>
  )
}
