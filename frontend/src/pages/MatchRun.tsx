import { useEffect, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Card, ErrorBox, Loading, Pager, RemoteBadge, Stat, fmtDate, fmtDateTime } from '../components/ui'
import {
  PAGE_SIZE,
  fmtDuration,
  getMatchResults,
  getMatchRun,
  getNewOnDay,
  matchResultsCsvUrl,
  newOnDayCsvUrl,
  isActive,
  type MatchNewItem,
  type MatchResult,
  type MatchRunSummary,
  type MatchStatus,
  type Tier,
} from '../lib/matches'

// ---- small pieces shared with the Resumes page ----------------------------------------------

const STATUS_STYLE: Record<MatchStatus, string> = {
  queued: 'bg-gray-100 text-gray-700',
  running: 'bg-blue-100 text-blue-800',
  ok: 'bg-emerald-100 text-emerald-800',
  failed: 'bg-rose-100 text-rose-800',
}

export function StatusBadge({ run }: { run: Pick<MatchRunSummary, 'status' | 'error'> }) {
  return (
    <Badge className={STATUS_STYLE[run.status]}>
      {run.status}
      {run.status === 'failed' && run.error ? ` · ${run.error}` : ''}
    </Badge>
  )
}

export function ReasonBadge({ reason }: { reason: string }) {
  return (
    <Badge className={reason === 'config_change' ? 'bg-violet-100 text-violet-800' : 'bg-gray-100 text-gray-600'}>
      {reason === 'config_change' ? 'config change' : reason}
    </Badge>
  )
}

// ---- results table ------------------------------------------------------------------------

const TIER_STYLE: Record<Tier, string> = {
  A: 'bg-emerald-600 text-white',
  B: 'bg-sky-600 text-white',
  C: 'bg-gray-300 text-gray-800',
}

const EXP_SOURCE: Record<MatchResult['exp_source'], string> = {
  stated: 'stated',
  description: 'from description',
  title_level: 'from title level',
  similar_titles: 'similar titles',
  unknown: 'unknown',
}

const pct = (x: number | null) => (x == null ? '—' : x.toFixed(2))

function years(r: MatchResult) {
  if (r.exp_source === 'unknown') return null
  const lo = r.exp_min ?? 0
  return r.exp_max == null ? `${lo}+ y` : `${lo}–${r.exp_max} y`
}

function ScoreCell({ value, title }: { value: number | null; title?: string }) {
  return (
    <td className="px-2 py-2 text-right tabular-nums" title={title}>
      {pct(value)}
    </td>
  )
}

function ResultRow({ r, newView }: { r: MatchResult | MatchNewItem; newView: boolean }) {
  return (
    <tr className="border-t align-top">
      <td className="px-2 py-2">
        <Badge className={`font-semibold ${TIER_STYLE[r.tier]}`}>{r.tier}</Badge>
      </td>
      <td className="px-2 py-2 text-right font-semibold tabular-nums">{r.score.toFixed(3)}</td>
      <td className="max-w-[22rem] px-2 py-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Link to={`/jobs/${r.job_id}`} className="font-medium text-gray-900 hover:text-blue-700 hover:underline">
            {r.role_title ?? <i className="text-gray-400">untitled</i>}
          </Link>
          <RemoteBadge workplace={r.workplace_type} />
          {r.no_description && (
            <Badge className="bg-gray-100 text-gray-700">No description, check the posting</Badge>
          )}
          {!newView && r.new_in_run && <Badge className="bg-amber-100 text-amber-800">new in run</Badge>}
          {(newView || r.new_in_day) && <Badge className="bg-orange-100 text-orange-800">new today</Badge>}
        </div>
        <div className="text-xs text-gray-600">
          {r.company_name}
          {r.location_raw ? ` · ${r.location_raw}` : ''}
        </div>
        <div className="text-xs text-gray-400">matched as “{r.matched_resume_title}”</div>
        {'first_matched_at' in r && (
          <div className="text-xs text-gray-400">
            first matched by run {r.run_id} · {fmtDateTime(r.first_matched_at)}
          </div>
        )}
      </td>
      <ScoreCell value={r.title_score} title={`overlap ${pct(r.title_overlap)} · embedding ${pct(r.title_emb)}`} />
      <ScoreCell
        value={r.no_description ? null : r.req_score}
        title={
          r.no_description
            ? `unknown: scored as ${pct(r.req_score)}`
            : `keywords ${pct(r.req_keyword)} · embedding ${pct(r.req_embedding)}`
        }
      />
      <td className="px-2 py-2 text-right tabular-nums" title={EXP_SOURCE[r.exp_source]}>
        {pct(r.exp_score)}
        {years(r) && <div className="text-xs text-gray-400">{years(r)}</div>}
        <div className="text-xs text-gray-400">{EXP_SOURCE[r.exp_source]}</div>
      </td>
      <td className="px-2 py-2 text-right tabular-nums">
        {pct(r.recency_score)}
        <div className="text-xs text-gray-400">{r.age_days == null ? 'no date' : `${r.age_days}d old`}</div>
      </td>
      <td className="max-w-[18rem] px-2 py-2">
        <div className="flex flex-wrap gap-1">
          {r.skills_matched.map((s) => (
            <Badge key={s} className="bg-emerald-50 text-emerald-800">
              {s}
            </Badge>
          ))}
          {r.skills_missing.map((s) => (
            <Badge key={s} className="bg-rose-50 text-rose-700">
              {s}
            </Badge>
          ))}
        </div>
      </td>
    </tr>
  )
}

function ResultsTable({ items, newView }: { items: (MatchResult | MatchNewItem)[]; newView: boolean }) {
  if (!items.length) return <p className="p-4 text-sm text-gray-500">No jobs match these filters.</p>
  const th = 'px-2 py-2 text-xs font-medium uppercase tracking-wide text-gray-500'
  return (
    <div className="overflow-x-auto rounded-lg border bg-white">
      <table className="w-full text-sm">
        <thead className="bg-gray-50">
          <tr>
            <th className={`${th} text-left`}>Tier</th>
            <th className={`${th} text-right`}>Score</th>
            <th className={`${th} text-left`}>Job</th>
            <th className={`${th} text-right`}>Title</th>
            <th className={`${th} text-right`}>Reqs</th>
            <th className={`${th} text-right`}>Exp</th>
            <th className={`${th} text-right`}>Recency</th>
            <th className={`${th} text-left`}>Skills (have / missing)</th>
          </tr>
        </thead>
        <tbody>
          {items.map((r) => (
            <ResultRow key={`${r.run_id}-${r.job_id}`} r={r} newView={newView} />
          ))}
        </tbody>
      </table>
    </div>
  )
}

// ---- page ---------------------------------------------------------------------------------

const ALL_TIERS: Tier[] = ['A', 'B', 'C']

export default function MatchRun() {
  const { id, runId } = useParams()
  const resumeId = Number(id)
  const run_id = Number(runId)
  const qc = useQueryClient()
  const [sp, setSp] = useSearchParams()
  const [showConfig, setShowConfig] = useState(false)

  // filters live in the URL: tier (repeated), new=run, remote=true, view=new, page
  const tiers = (sp.getAll('tier').filter((t) => ALL_TIERS.includes(t as Tier)) as Tier[])
  const activeTiers: Tier[] = tiers.length ? tiers : ['A', 'B']
  const newInRun = sp.get('new') === 'run'
  const remote = sp.get('remote') === 'true'
  const newView = sp.get('view') === 'new'
  const page = Math.max(1, Number(sp.get('page')) || 1)
  // starts from the live URL, not this render's `sp`: two quick clicks (before a re-render)
  // must not undo each other (react-router's updater form also passes the render's params)
  const patch = (changes: Record<string, string | string[] | null>) => {
    const next = new URLSearchParams(window.location.search)
    for (const [k, v] of Object.entries(changes)) {
      next.delete(k)
      if (Array.isArray(v)) v.forEach((x) => next.append(k, x))
      else if (v !== null) next.set(k, v)
    }
    if (!('page' in changes)) next.delete('page')
    setSp(next, { replace: true })
  }

  const runQ = useQuery({
    queryKey: ['match-run', run_id],
    queryFn: () => getMatchRun(run_id),
    refetchInterval: (q) => (q.state.data && isActive(q.state.data.status) ? 2000 : false),
  })
  const run = runQ.data
  const done = run?.status === 'ok'

  // when the run finishes while the page is open, refresh the resume's day list once
  const status = run?.status
  useEffect(() => {
    if (status && !isActive(status)) qc.invalidateQueries({ queryKey: ['match-days', resumeId] })
  }, [status, resumeId, qc])

  const resultsQ = useQuery({
    queryKey: ['match-results', run_id, activeTiers, newInRun, remote, page],
    queryFn: () => getMatchResults(run_id, { tiers: activeTiers, newInRun, remote, page }),
    enabled: done && !newView,
  })
  const newQ = useQuery({
    queryKey: ['match-new', resumeId, run?.match_day, remote, page],
    queryFn: () => getNewOnDay(resumeId, run!.match_day, { remote, page }),
    enabled: done && newView,
  })

  if (runQ.isLoading) return <Loading />
  if (runQ.error) return <ErrorBox error={runQ.error} />
  if (!run) return null
  const table = newView ? newQ : resultsQ

  return (
    <div className="mx-auto max-w-7xl space-y-4 p-4">
      <div>
        <Link to={`/resumes/${resumeId}`} className="text-xs text-blue-700 hover:underline">
          ← {run.resume_name ?? `resume ${resumeId}`}
        </Link>
        <h1 className="mt-1 flex flex-wrap items-center gap-2 text-xl font-semibold">
          Match run {run.id}
          <span className="text-base font-normal text-gray-500">· {fmtDate(run.match_day)}</span>
          <ReasonBadge reason={run.reason} />
          <StatusBadge run={run} />
        </h1>
        {isActive(run.status) && (
          <p className="mt-1 text-sm text-blue-800">
            <span className="mr-1.5 inline-block h-2 w-2 animate-pulse rounded-full bg-blue-600" />
            {run.stage ?? run.status}
          </p>
        )}
      </div>

      <Card
        title="Run"
        aside={
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-mono" title={run.config.hash}>
              config {run.config.hash.slice(0, 8)}
            </span>
            {!run.config.is_current && <Badge className="bg-amber-100 text-amber-800">not the current config</Badge>}
            <button type="button" className="text-blue-700 hover:underline" onClick={() => setShowConfig(!showConfig)}>
              {showConfig ? 'Hide' : 'Show'} config
            </button>
          </span>
        }
      >
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
          <Stat label="Active jobs" value={run.active_jobs?.toLocaleString()} />
          <Stat label="Shortlisted" value={run.shortlisted?.toLocaleString()} />
          <Stat label="Tier A" value={run.tier_a} />
          <Stat label="Tier B" value={run.tier_b} />
          <Stat label="Tier C" value={run.tier_c?.toLocaleString()} />
          <Stat label="New in run" value={run.new_in_run} />
          <Stat label="New today" value={run.new_in_day} />
          <Stat label="Duration" value={fmtDuration(run.duration_s)} />
        </div>
        <p className="mt-2 text-xs text-gray-500">
          Started {fmtDateTime(run.started_at ?? run.created_at)} · {run.embedding_model}
        </p>
        {showConfig && (
          <pre className="mt-3 max-h-[28rem] overflow-auto rounded-lg border bg-gray-900 p-3 text-xs text-gray-100">
            {run.config.raw_text}
          </pre>
        )}
      </Card>

      {done && (
        <>
          <div className="flex flex-wrap items-center gap-4 rounded-lg border bg-white px-3 py-2 text-sm">
            <div className="flex overflow-hidden rounded border">
              {[
                ['results', 'This run'],
                ['new', 'New today'],
              ].map(([v, label]) => (
                <button
                  key={v}
                  type="button"
                  onClick={() => patch({ view: v === 'new' ? 'new' : null })}
                  className={`px-3 py-1 ${(v === 'new') === newView ? 'bg-blue-600 text-white' : 'bg-white text-gray-700 hover:bg-gray-50'}`}
                >
                  {label}
                </button>
              ))}
            </div>
            {!newView && (
              <>
                <span className="flex items-center gap-2">
                  {ALL_TIERS.map((t) => (
                    <label key={t} className="flex items-center gap-1">
                      <input
                        type="checkbox"
                        checked={activeTiers.includes(t)}
                        onChange={(e) => {
                          const next = e.target.checked ? [...activeTiers, t] : activeTiers.filter((x) => x !== t)
                          patch({ tier: ALL_TIERS.filter((x) => next.includes(x)) })
                        }}
                      />
                      Tier {t}
                    </label>
                  ))}
                </span>
                <label className="flex items-center gap-1">
                  <input type="checkbox" checked={newInRun} onChange={(e) => patch({ new: e.target.checked ? 'run' : null })} />
                  New in run
                </label>
              </>
            )}
            <label className="flex items-center gap-1">
              <input type="checkbox" checked={remote} onChange={(e) => patch({ remote: e.target.checked ? 'true' : null })} />
              Remote only
            </label>
            {table.data && (
              <span className="ml-auto flex items-center gap-3">
                <span className="text-gray-500">
                  {table.data.total.toLocaleString()} job{table.data.total === 1 ? '' : 's'}
                </span>
                {table.data.total > 0 && (
                  <a
                    className="rounded border bg-white px-2 py-1 hover:bg-gray-50"
                    title="Every job in the current filter (all pages), with apply link, tier and scores"
                    href={
                      newView
                        ? newOnDayCsvUrl(resumeId, run.match_day, remote)
                        : matchResultsCsvUrl(run_id, { tiers: activeTiers, newInRun, remote })
                    }
                  >
                    Download CSV
                  </a>
                )}
              </span>
            )}
          </div>
          {newView && (
            <p className="text-xs text-gray-500">
              Every job first matched (tier A or B) for this resume on {fmtDate(run.match_day)}, with the scores of the run
              that first matched it.
            </p>
          )}
          {table.isLoading && <Loading />}
          {table.error && <ErrorBox error={table.error} />}
          {table.data && (
            <>
              <ResultsTable items={table.data.items} newView={newView} />
              <Pager
                page={page}
                pageSize={PAGE_SIZE}
                total={table.data.total}
                onPage={(p) => patch({ page: String(p) })}
              />
            </>
          )}
        </>
      )}
    </div>
  )
}
