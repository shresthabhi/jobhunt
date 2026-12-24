import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, type LiveDone, type LiveResponse, type LiveRunning, type Run } from '../lib/api'
import { ErrorBox, Loading, fmtDateTime } from '../components/ui'
import { utc } from '../lib/lastVisit'

const STATUS: Record<string, { label: string; dot: string; pill: string }> = {
  OK: { label: 'Done', dot: 'bg-emerald-500', pill: 'bg-emerald-100 text-emerald-800' },
  FAILED: { label: 'Failed', dot: 'bg-rose-500', pill: 'bg-rose-100 text-rose-800' },
  BLOCKED: { label: 'Blocked', dot: 'bg-amber-500', pill: 'bg-amber-100 text-amber-800' },
  NO_ADAPTER: { label: 'Skipped (no adapter)', dot: 'bg-gray-300', pill: 'bg-gray-100 text-gray-600' },
  DEFERRED: { label: 'Put off (site refusing)', dot: 'bg-violet-300', pill: 'bg-violet-100 text-violet-800' },
}

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [active])
  return now
}

function dur(seconds: number) {
  const s = Math.max(0, Math.round(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  return h ? `${h}h ${m}m` : m ? `${m}m ${sec.toString().padStart(2, '0')}s` : `${sec}s`
}

const since = (iso: string | null | undefined, now: number) => (iso ? (now - utc(iso).getTime()) / 1000 : 0)

function shortUrl(u: string | null) {
  if (!u) return '—'
  try {
    const x = new URL(u)
    const path = x.pathname.length > 48 ? x.pathname.slice(0, 45) + '…' : x.pathname
    return `${x.host}${path}`
  } catch {
    return u.slice(0, 60)
  }
}

export default function LiveScrape() {
  const [runId, setRunId] = useState<number | null>(null)
  const runs = useQuery({ queryKey: ['runs'], queryFn: () => api<Run[]>('/runs?limit=20&kind=scrape') })
  const live = useQuery({
    queryKey: ['scrape-live', runId],
    queryFn: () => api<LiveResponse>(`/scrape/live${runId ? `?run_id=${runId}` : ''}`),
    refetchInterval: (q) => (q.state.data?.running ? 2000 : false),
  })
  const running = live.data?.running ?? false
  const now = useNow(running)

  if (live.isLoading) return <Loading />
  if (live.error) return <ErrorBox error={live.error} />
  const data = live.data!
  if (!data.run) return <p className="p-6 text-sm text-gray-600">No scrape has run yet.</p>

  return (
    <div className="mx-auto max-w-7xl space-y-4 p-4">
      <RunHeader data={data} now={now} runs={runs.data ?? []} runId={runId} setRunId={setRunId} />
      {data.state ? <Body data={data} now={now} /> : <RunTotalsOnly run={data.run} />}
    </div>
  )
}

function RunHeader({
  data,
  now,
  runs,
  runId,
  setRunId,
}: {
  data: LiveResponse
  now: number
  runs: Run[]
  runId: number | null
  setRunId: (n: number | null) => void
}) {
  const run = data.run!
  const st = data.state
  const stalled = st?.source === 'live' && st.stale && run.status === 'running'
  const state = data.running ? 'Running' : stalled ? 'Stopped unexpectedly' : run.status === 'done' ? 'Finished' : run.status === 'failed' ? 'Failed / stopped' : run.status
  const tone = data.running ? 'bg-blue-600 text-white' : run.status === 'done' ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'
  const end = run.finished_at ? utc(run.finished_at).getTime() : now
  return (
    <header className="flex flex-wrap items-center gap-x-4 gap-y-2">
      <h1 className="text-xl font-semibold">Scrape run #{run.id}</h1>
      <span className={`flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold ${tone}`}>
        {data.running && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-white" aria-hidden />}
        {state}
      </span>
      <span className="text-sm text-gray-600">
        {run.trigger} · {run.scope ?? 'all companies'} · started {fmtDateTime(run.started_at)} ·{' '}
        {data.running ? 'running for' : 'took'} {dur((end - utc(run.started_at).getTime()) / 1000)}
      </span>
      <label className="ml-auto flex items-center gap-2 text-sm">
        <span className="text-gray-500">Run</span>
        <select
          className="rounded border bg-white px-2 py-1"
          value={runId ?? ''}
          onChange={(e) => setRunId(e.target.value ? Number(e.target.value) : null)}
        >
          <option value="">Current / latest</option>
          {runs.map((r) => (
            <option key={r.id} value={r.id}>
              #{r.id} · {r.status} · {fmtDateTime(r.started_at)}
            </option>
          ))}
        </select>
      </label>
    </header>
  )
}

function Body({ data, now }: { data: LiveResponse; now: number }) {
  const st = data.state!
  const done = st.done
  const running = Object.values(st.running ?? {})
  const by = (s: string) => done.filter((d) => d.status === s)
  const ok = by('OK')
  const total = st.total ?? done.length + running.length
  const pending = Math.max(0, total - done.length - running.length)
  const sum = (k: keyof LiveDone) => ok.reduce((a, d) => a + ((d[k] as number | null) ?? 0), 0)
  const jobs = sum('jobs')
  const fresh = sum('new')
  const detail = st.source === 'live'

  const segs = [
    ['OK', ok.length],
    ['FAILED', by('FAILED').length],
    ['BLOCKED', by('BLOCKED').length],
    ['NO_ADAPTER', by('NO_ADAPTER').length],
    ['DEFERRED', by('DEFERRED').length],
  ] as const

  return (
    <>
      {!detail && (
        <p className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          This run started before live tracking existed, so its progress is rebuilt from the scrape log. Finished
          companies, their job counts and new jobs are shown; companies still in progress, and the updated vs unchanged
          split, aren't available. Runs started from now on show everything live.
        </p>
      )}

      {/* progress */}
      <section className="rounded border bg-white p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
          <span>
            <b className="text-lg tabular-nums">{done.length}</b> of {total} companies finished
            {data.running && running.length > 0 && <> · <b>{running.length}</b> in progress</>}
            {detail ? pending > 0 && <> · {pending} waiting to start</> : total > done.length && <> · {total - done.length} not finished yet</>}
          </span>
          <span className="tabular-nums text-gray-600">{total ? Math.round((100 * done.length) / total) : 0}%</span>
        </div>
        <div className="mt-2 flex h-3 overflow-hidden rounded bg-gray-100" role="img" aria-label="Progress by outcome">
          {segs.map(([k, n]) => (
            <div key={k} className={STATUS[k].dot} style={{ width: `${(100 * n) / total}%` }} title={`${STATUS[k].label}: ${n}`} />
          ))}
          {running.length > 0 && (
            <div className="animate-pulse bg-blue-500" style={{ width: `${(100 * running.length) / total}%` }} title={`In progress: ${running.length}`} />
          )}
        </div>
        <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-7">
          <Tile label="Done" value={ok.length} tone="text-emerald-700" />
          <Tile label="Failed" value={by('FAILED').length} tone="text-rose-700" />
          <Tile label="Blocked" value={by('BLOCKED').length} tone="text-amber-700" />
          <Tile label="Skipped (no adapter)" value={by('NO_ADAPTER').length} tone="text-gray-500" />
          <Tile label="Put off (site refusing)" value={by('DEFERRED').length} tone="text-violet-700" />
          <Tile label="In progress" value={detail ? running.length : '—'} tone="text-blue-700" />
          <Tile label="Waiting to start" value={detail ? pending : '—'} tone="text-gray-700" />
        </div>
      </section>

      {/* jobs */}
      <section className="rounded border bg-white p-4">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-gray-500">Jobs from finished companies</h2>
        <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
          <Tile label="Jobs seen" value={jobs} />
          <Tile label="New (first time seen)" value={fresh} tone="text-blue-700" />
          <Tile label="Already stored (old)" value={jobs - fresh} />
          <Tile label="…of which changed" value={detail ? sum('updated') : '—'} />
          <Tile label="Closed (gone from site)" value={sum('closed')} tone="text-rose-700" />
        </div>
        {fresh > 0 && (
          <p className="mt-2 text-sm">
            <Link className="text-blue-700 hover:underline" to={`/?run_id=${st.run_id}&include_closed=true`}>
              See the {fresh.toLocaleString()} new jobs →
            </Link>
          </p>
        )}
      </section>

      {detail && <ProcessPanel data={data} now={now} />}
      {detail && data.running && <RunningTable rows={running} now={now} />}
      <FinishedTable rows={done} />
    </>
  )
}

function Tile({ label, value, tone = '' }: { label: string; value: number | string; tone?: string }) {
  return (
    <div className="rounded border border-gray-100 bg-gray-50 px-3 py-2">
      <div className={`text-xl font-semibold tabular-nums ${tone}`}>{typeof value === 'number' ? value.toLocaleString() : value}</div>
      <div className="text-xs text-gray-500">{label}</div>
    </div>
  )
}

const PHASES: Record<string, string> = {
  starting: 'Starting up',
  scraping: 'Scraping companies',
  saving: 'Saving run results',
  done: 'Finished',
  failed: 'Stopped with an error',
}

function ProcessPanel({ data, now }: { data: LiveResponse; now: number }) {
  const st = data.state!
  const lag = since(st.updated_at, now)
  return (
    <section className="rounded border bg-white p-4 text-sm">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-gray-500">Process</h2>
      <dl className="mt-2 grid gap-x-6 gap-y-1 sm:grid-cols-2">
        <div><dt className="inline text-gray-500">Stage: </dt><dd className="inline font-medium">{PHASES[st.phase ?? ''] ?? st.phase}</dd>{st.phase_detail && <span className="text-gray-600"> · {st.phase_detail}</span>}</div>
        <div><dt className="inline text-gray-500">Command: </dt><dd className="inline font-mono text-xs">{st.command}</dd></div>
        <div><dt className="inline text-gray-500">Process ID: </dt><dd className="inline font-mono text-xs">{st.pid}</dd></div>
        <div><dt className="inline text-gray-500">Companies at a time: </dt><dd className="inline">{st.concurrency}</dd></div>
        <div>
          <dt className="inline text-gray-500">Last heartbeat: </dt>
          <dd className={`inline ${st.stale ? 'font-medium text-rose-700' : ''}`}>
            {st.stale ? `${dur(lag)} ago: the scrape process has stopped responding` : `${dur(lag)} ago`}
          </dd>
        </div>
        <div><dt className="inline text-gray-500">Started by: </dt><dd className="inline">{st.trigger}</dd></div>
      </dl>
    </section>
  )
}

function RunningTable({ rows, now }: { rows: LiveRunning[]; now: number }) {
  const sorted = [...rows].sort((a, b) => utc(a.started_at).getTime() - utc(b.started_at).getTime())
  return (
    <section>
      <h2 className="mb-2 text-lg font-semibold">In progress now</h2>
      {sorted.length === 0 ? (
        <p className="text-sm text-gray-500">No company is being scraped right now.</p>
      ) : (
        <div className="overflow-x-auto rounded border bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b bg-gray-50 text-xs uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-3 py-2">Company</th>
                <th className="pr-3">Doing</th>
                <th className="pr-3 text-right">Time</th>
                <th className="pr-3 text-right">Requests</th>
                <th className="pr-3">Last request</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((r) => {
                const idle = since(r.last_request_at ?? r.started_at, now)
                return (
                  <tr key={r.company} className="border-b align-top">
                    <td className="min-w-[9rem] px-3 py-2">
                      <div className="font-medium">{r.company}</div>
                      <div className="font-mono text-xs text-gray-500">{r.adapter}</div>
                    </td>
                    <td className="min-w-[11rem] pr-3 py-2">
                      <div>{r.stage}</div>
                      {r.activity && <div className="text-xs font-medium text-amber-700">{r.activity}</div>}
                    </td>
                    <td className="whitespace-nowrap pr-3 py-2 text-right tabular-nums">{dur(since(r.started_at, now))}</td>
                    <td className="pr-3 py-2 text-right tabular-nums">
                      {r.requests.toLocaleString()}
                      {r.cache_hits > 0 && <div className="text-xs text-gray-500">+{r.cache_hits} cached</div>}
                    </td>
                    <td className="max-w-sm pr-3 py-2 text-xs">
                      <div className="truncate font-mono" title={r.last_url ?? ''}>{shortUrl(r.last_url)}</div>
                      <div className="text-gray-500">
                        {r.last_status ? `HTTP ${r.last_status}` : 'waiting for first response'}
                        {r.last_request_at && ` · ${dur(idle)} ago`}
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-1 text-xs text-gray-500">
        Each site gets about one request per second (3 s for Workday), so companies with thousands of jobs take a while.
      </p>
    </section>
  )
}

const FILTERS = [
  ['ALL', 'All'],
  ['OK', 'Done'],
  ['FAILED', 'Failed'],
  ['BLOCKED', 'Blocked'],
  ['NO_ADAPTER', 'Skipped'],
  ['DEFERRED', 'Put off'],
] as const

function FinishedTable({ rows }: { rows: LiveDone[] }) {
  const [filter, setFilter] = useState<string>('ALL')
  const [q, setQ] = useState('')
  const counts = useMemo(() => {
    const c: Record<string, number> = { ALL: rows.length }
    rows.forEach((r) => (c[r.status] = (c[r.status] ?? 0) + 1))
    return c
  }, [rows])
  const shown = rows
    .filter((r) => (filter === 'ALL' || r.status === filter) && (!q || r.company.toLowerCase().includes(q.toLowerCase())))
    .slice()
    .reverse() // most recent first
  return (
    <section>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h2 className="mr-2 text-lg font-semibold">Finished companies</h2>
        {FILTERS.map(([k, l]) => (
          <button
            key={k}
            onClick={() => setFilter(k)}
            className={`rounded px-2 py-0.5 text-sm ${filter === k ? 'bg-gray-900 text-white' : 'bg-white ring-1 ring-gray-200'}`}
          >
            {l} {counts[k] ?? 0}
          </button>
        ))}
        <input
          className="ml-auto rounded border px-2 py-1 text-sm"
          placeholder="Find company"
          aria-label="Find company"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      <div className="max-h-[70vh] overflow-auto rounded border bg-white">
        <table className="w-full text-left text-sm">
          <thead className="sticky top-0 border-b bg-gray-50 text-xs uppercase tracking-wide text-gray-500">
            <tr>
              <th className="px-3 py-2">Company</th>
              <th className="pr-3">Result</th>
              <th className="pr-3 text-right">Jobs</th>
              <th className="pr-3 text-right">New</th>
              <th className="pr-3 text-right">Old</th>
              <th className="pr-3 text-right">Changed</th>
              <th className="pr-3 text-right">Closed</th>
              <th className="pr-3 text-right">Time</th>
              <th className="pr-3">Finished</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => {
              const s = STATUS[r.status] ?? STATUS.FAILED
              const okRow = r.status === 'OK'
              return (
                <tr key={r.company + r.finished_at} className="border-b align-top">
                  <td className="px-3 py-1.5">
                    <div className="font-medium">{r.company}</div>
                    {r.adapter && <div className="font-mono text-xs text-gray-500">{r.adapter}</div>}
                  </td>
                  <td className="max-w-md pr-3 py-1.5">
                    <span className={`rounded px-1.5 py-0.5 text-xs ${s.pill}`}>{s.label}</span>
                    {r.error && <div className="mt-0.5 line-clamp-2 text-xs text-gray-600" title={r.error}>{r.error}</div>}
                    {r.closing_skipped && <div className="mt-0.5 text-xs text-amber-700">closing skipped: {r.closing_skipped}</div>}
                  </td>
                  <td className="pr-3 py-1.5 text-right tabular-nums">{okRow ? r.jobs ?? 0 : ''}</td>
                  <td className="pr-3 py-1.5 text-right tabular-nums">
                    {okRow && (r.new ? <span className="font-semibold text-blue-700">+{r.new}</span> : 0)}
                  </td>
                  <td className="pr-3 py-1.5 text-right tabular-nums">{okRow ? (r.jobs ?? 0) - (r.new ?? 0) : ''}</td>
                  <td className="pr-3 py-1.5 text-right tabular-nums">{okRow ? r.updated ?? '—' : ''}</td>
                  <td className="pr-3 py-1.5 text-right tabular-nums">{okRow && (r.closed ? <span className="text-rose-700">−{r.closed}</span> : 0)}</td>
                  <td className="pr-3 py-1.5 text-right tabular-nums text-xs">{r.duration_s != null ? dur(r.duration_s) : ''}</td>
                  <td className="pr-3 py-1.5 whitespace-nowrap text-xs text-gray-500">{fmtDateTime(r.finished_at)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
        {shown.length === 0 && <p className="p-4 text-sm text-gray-500">Nothing here yet.</p>}
      </div>
    </section>
  )
}

function RunTotalsOnly({ run }: { run: Run }) {
  return (
    <p className="rounded border bg-white p-4 text-sm text-gray-600">
      No per-company detail was recorded for this run. Totals: {run.companies_ok} companies OK, {run.companies_failed} failed,{' '}
      {run.jobs_seen.toLocaleString()} jobs seen, {run.jobs_new.toLocaleString()} new, {run.jobs_closed.toLocaleString()} closed.
    </p>
  )
}
