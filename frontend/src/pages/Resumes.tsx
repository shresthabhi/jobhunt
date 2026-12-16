import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, send } from '../lib/api'
import {
  fmtLocation,
  fmtPartial,
  fmtRange,
  uploadResume,
  type ResumeComputed,
  type ResumeFacts,
  type ResumeInferred,
  type ResumeProfile,
  type ResumeSummary,
  type Skill,
} from '../lib/resume'
import { Badge, Card, ErrorBox, Loading, Stat, ago, fmtDate } from '../components/ui'
import {
  errorText,
  fmtDuration,
  getMatchDays,
  getMatchRun,
  getScoringConfig,
  isActive,
  startMatch,
  utcTime,
} from '../lib/matches'
import { ReasonBadge, StatusBadge } from './MatchRun'

const label = (s: string) => s.replace(/_/g, ' ')

// ---- upload + list ------------------------------------------------------------------------

function Uploader() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const input = useRef<HTMLInputElement>(null)
  const [drag, setDrag] = useState(false)
  const [isTest, setIsTest] = useState(true)
  const m = useMutation({
    mutationFn: (file: File) => uploadResume(file, isTest),
    onSuccess: (p) => {
      qc.invalidateQueries({ queryKey: ['resumes'] })
      qc.setQueryData(['resume', p.id], p)
      navigate(`/resumes/${p.id}`)
    },
  })
  const pick = (files: FileList | null) => files?.[0] && m.mutate(files[0])

  return (
    <div>
      <button
        type="button"
        onClick={() => input.current?.click()}
        onDragOver={(e) => {
          e.preventDefault()
          setDrag(true)
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDrag(false)
          pick(e.dataTransfer.files)
        }}
        disabled={m.isPending}
        className={`w-full rounded-lg border-2 border-dashed p-5 text-center text-sm ${
          drag ? 'border-blue-500 bg-blue-50' : 'border-gray-300 bg-white hover:border-gray-400'
        }`}
      >
        {m.isPending ? (
          <span className="text-gray-600">Uploading…</span>
        ) : (
          <>
            <span className="font-medium text-gray-800">Upload a resume</span>
            <span className="block text-xs text-gray-500">PDF, TXT or MD · drop it here or click</span>
          </>
        )}
      </button>
      <label className="mt-2 flex items-center gap-2 px-1 text-xs text-gray-600">
        <input type="checkbox" checked={isTest} onChange={(e) => setIsTest(e.target.checked)} />
        Mark as test resume
      </label>
      <input
        ref={input}
        type="file"
        accept=".pdf,.txt,.md"
        className="hidden"
        onChange={(e) => {
          pick(e.target.files)
          e.target.value = ''
        }}
      />
      {m.error && <ErrorBox error={m.error} />}
    </div>
  )
}

function ResumeList({ activeId }: { activeId?: number }) {
  const q = useQuery({ queryKey: ['resumes'], queryFn: () => api<ResumeSummary[]>('/resumes') })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  if (!q.data!.length) return <p className="px-1 text-xs text-gray-500">Uploaded resumes show up here.</p>
  return (
    <ul className="space-y-1">
      {q.data!.map((r) => (
        <li key={r.id}>
          <Link
            to={`/resumes/${r.id}`}
            className={`block rounded-md px-2.5 py-2 text-sm ${
              r.id === activeId ? 'bg-blue-50 text-blue-800' : 'hover:bg-gray-100'
            }`}
          >
            <div className="flex items-center gap-2">
              <span className="truncate font-medium">{r.name ?? r.filename}</span>
              {r.is_test && <Badge className="bg-amber-100 text-amber-800">test</Badge>}
              {r.status !== 'ok' && (
                <Badge className={r.status === 'failed' ? 'bg-rose-100 text-rose-800' : 'bg-gray-100 text-gray-600'}>
                  {r.status === 'uploaded' ? 'not extracted' : r.status}
                </Badge>
              )}
            </div>
            <div className="truncate text-xs text-gray-500">
              {r.filename} · {ago(r.created_at)}
            </div>
          </Link>
        </li>
      ))}
    </ul>
  )
}

// ---- profile view -------------------------------------------------------------------------

const FIT_STYLE = {
  core: 'border-emerald-200 bg-emerald-50',
  adjacent: 'border-sky-200 bg-sky-50',
  stretch: 'border-amber-200 bg-amber-50',
} as const

function Inferred({ inf }: { inf: ResumeInferred }) {
  return (
    <Card title="Inferred by the model" aside="judgement, not facts from the resume">
      <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
        <Badge className="bg-violet-100 text-violet-800">{inf.seniority}</Badge>
        <span className="font-medium">{inf.primary_function}</span>
        {inf.domains.map((d) => (
          <Badge key={d} className="bg-gray-100 text-gray-700">
            {d}
          </Badge>
        ))}
      </div>
      <p className="mb-4 text-xs text-gray-600">{inf.seniority_reason}</p>

      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-gray-500">Roles they'd be open to</h3>
      <div className="grid gap-2 sm:grid-cols-3">
        {(['core', 'adjacent', 'stretch'] as const).map((fit) => (
          <div key={fit} className={`rounded-md border p-2.5 ${FIT_STYLE[fit]}`}>
            <div className="mb-1.5 text-xs font-semibold capitalize text-gray-700">{fit}</div>
            <ul className="space-y-2">
              {inf.target_roles
                .filter((r) => r.fit === fit)
                .map((r) => (
                  <li key={r.title}>
                    <div className="text-sm font-medium">{r.title}</div>
                    <div className="text-xs text-gray-600">{r.reason}</div>
                  </li>
                ))}
            </ul>
          </div>
        ))}
      </div>

      {inf.strengths.length > 0 && (
        <>
          <h3 className="mb-1 mt-4 text-xs font-semibold uppercase tracking-wide text-gray-500">Strengths</h3>
          <ul className="list-disc space-y-0.5 pl-5 text-sm">
            {inf.strengths.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        </>
      )}
      {inf.search_keywords.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-1">
          {inf.search_keywords.map((k) => (
            <Badge key={k} className="bg-gray-100 text-gray-600">
              {k}
            </Badge>
          ))}
        </div>
      )}
    </Card>
  )
}

function Computed({ c }: { c: ResumeComputed }) {
  return (
    <Card title="Computed from dates" aside="worked out in Python">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat label="Years experience" value={c.years_experience} />
        <Stat label="Incl. internships" value={c.years_experience_incl_internships} />
        <Stat label="Highest degree" value={c.highest_degree && label(c.highest_degree)} />
        <Stat label="Years since graduation" value={c.years_since_graduation} />
      </div>
    </Card>
  )
}

const EVIDENCE_STYLE: Record<Skill['evidence'], string> = {
  used_in_experience: 'bg-emerald-100 text-emerald-800',
  used_in_project: 'bg-sky-100 text-sky-800',
  listed_only: 'bg-gray-100 text-gray-600',
}

function Skills({ skills, c }: { skills: Skill[]; c: ResumeComputed | null }) {
  const byCat = new Map<string, Skill[]>()
  for (const s of skills) byCat.set(s.category, [...(byCat.get(s.category) ?? []), s])
  return (
    <Card
      title={`Skills (${skills.length})`}
      aside={
        <span className="flex gap-2">
          {Object.entries(EVIDENCE_STYLE).map(([k, cls]) => (
            <Badge key={k} className={cls}>
              {label(k)}
            </Badge>
          ))}
        </span>
      }
    >
      <div className="space-y-2">
        {[...byCat.entries()].map(([cat, list]) => (
          <div key={cat} className="flex gap-3">
            <div className="w-24 shrink-0 pt-0.5 text-xs capitalize text-gray-500">{cat}</div>
            <div className="flex flex-wrap gap-1">
              {list.map((s) => {
                const yrs = c?.skill_years[s.canonical_name]
                const last = c?.skill_last_used[s.canonical_name]
                return (
                  <Badge
                    key={s.canonical_name}
                    className={EVIDENCE_STYLE[s.evidence]}
                  >
                    <span title={s.name !== s.canonical_name ? `written as "${s.name}"` : undefined}>
                      {s.canonical_name}
                    </span>
                    {yrs ? <span className="opacity-70"> · {yrs}y{last && last !== 'current' ? ` (to ${last})` : ''}</span> : null}
                  </Badge>
                )
              })}
            </div>
          </div>
        ))}
      </div>
    </Card>
  )
}

function ExperienceCard({ facts }: { facts: ResumeFacts }) {
  return (
    <Card title={`Experience (${facts.experience.length})`}>
      <ol className="space-y-4">
        {facts.experience.map((e, i) => (
          <li key={i} className="border-l-2 border-gray-200 pl-3">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-medium">{e.title}</span>
              <span className="text-gray-600">· {e.company}</span>
              <span className="ml-auto text-xs text-gray-500">
                {fmtRange(e.start, e.end, e.is_current) || e.dates_raw}
              </span>
            </div>
            <div className="mt-0.5 flex flex-wrap gap-1 text-xs text-gray-500">
              {e.employment_type && <Badge className="bg-gray-100">{label(e.employment_type)}</Badge>}
              {e.workplace_type && <Badge className="bg-gray-100">{e.workplace_type}</Badge>}
              {fmtLocation(e.location) && <span>{fmtLocation(e.location)}</span>}
              {e.team_size_managed != null && <span>· managed {e.team_size_managed}</span>}
            </div>
            {e.description && <p className="mt-1.5 text-sm text-gray-700">{e.description}</p>}
            {e.bullets.length > 0 && (
              <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-sm text-gray-700">
                {e.bullets.map((b, j) => (
                  <li key={j}>{b}</li>
                ))}
              </ul>
            )}
            {e.achievements.length > 0 && (
              <div className="mt-1.5 flex flex-wrap gap-1">
                {e.achievements.map((a, j) => (
                  <Badge key={j} className="bg-amber-50 text-amber-800">
                    {a}
                  </Badge>
                ))}
              </div>
            )}
            {e.skills_used.length > 0 && (
              <div className="mt-1.5 text-xs text-gray-500">Used: {e.skills_used.join(', ')}</div>
            )}
          </li>
        ))}
      </ol>
    </Card>
  )
}

function EducationCard({ facts }: { facts: ResumeFacts }) {
  return (
    <Card title="Education">
      <ul className="space-y-3">
        {facts.education.map((e, i) => (
          <li key={i}>
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-medium">
                {[e.degree_name, e.field_of_study].filter(Boolean).join(', ') || label(e.degree_level ?? '')}
              </span>
              <span className="text-gray-600">· {e.institution}</span>
              <span className="ml-auto text-xs text-gray-500">{fmtRange(e.start, e.end)}</span>
            </div>
            <div className="text-xs text-gray-500">
              {[e.degree_level && label(e.degree_level), e.grade, ...e.honors].filter(Boolean).join(' · ')}
            </div>
            {e.coursework.length > 0 && (
              <div className="mt-0.5 text-xs text-gray-500">Coursework: {e.coursework.join(', ')}</div>
            )}
          </li>
        ))}
      </ul>
    </Card>
  )
}

/** Generic list card for the smaller sections (projects, awards, extracurriculars, ...). */
function ListCard<T>({
  title,
  items,
  render,
}: {
  title: string
  items: T[]
  render: (item: T) => { head: ReactNode; meta?: ReactNode; body?: ReactNode }
}) {
  if (!items.length) return null
  return (
    <Card title={title}>
      <ul className="space-y-2.5">
        {items.map((it, i) => {
          const r = render(it)
          return (
            <li key={i}>
              <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
                <span className="font-medium">{r.head}</span>
                {r.meta && <span className="ml-auto text-xs text-gray-500">{r.meta}</span>}
              </div>
              {r.body && <div className="text-sm text-gray-700">{r.body}</div>}
            </li>
          )
        })}
      </ul>
    </Card>
  )
}

function TestToggle({ p }: { p: ResumeProfile }) {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: (isTest: boolean) => send<ResumeProfile>('PATCH', `/resumes/${p.id}`, { is_test: isTest }),
    onSuccess: (updated) => {
      qc.setQueryData(['resume', p.id], updated)
      qc.invalidateQueries({ queryKey: ['resumes'] })
    },
  })
  return (
    <button
      type="button"
      disabled={m.isPending}
      onClick={() => m.mutate(!p.is_test)}
      title="Test resumes are experiments while the parser is being tuned"
      className={`rounded border px-1.5 py-0.5 ${
        p.is_test ? 'border-amber-300 bg-amber-50 text-amber-800' : 'border-gray-300 text-gray-600'
      }`}
    >
      {p.is_test ? 'Test resume · mark as real' : 'Real resume · mark as test'}
    </button>
  )
}

function ExtractButton({ p }: { p: ResumeProfile }) {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: () => send<ResumeProfile>('POST', `/resumes/${p.id}/extract`),
    onMutate: () => qc.invalidateQueries({ queryKey: ['resumes'] }),
    onSettled: (updated) => {
      if (updated) qc.setQueryData(['resume', p.id], updated)
      qc.invalidateQueries({ queryKey: ['resumes'] })
      qc.invalidateQueries({ queryKey: ['resume', p.id] })
    },
  })
  const busy = m.isPending || p.status === 'extracting'
  const first = p.status === 'uploaded'
  return (
    <span className="inline-flex flex-col gap-1">
      <button
        type="button"
        disabled={busy}
        onClick={() => m.mutate()}
        className={
          first
            ? 'rounded-md bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:bg-blue-300'
            : 'rounded border border-gray-300 px-1.5 py-0.5 text-xs text-gray-700 hover:bg-gray-50 disabled:text-gray-400'
        }
      >
        {busy ? 'Extracting… about 20–30 seconds' : first ? 'Extract content' : 'Re-extract'}
      </button>
      {m.error && <ErrorBox error={m.error} />}
    </span>
  )
}

function Matches({ resumeId }: { resumeId: number }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  // fetched again on window focus, so fixing scoring.yaml and switching back enables the button
  const cfg = useQuery({
    queryKey: ['scoring-config'],
    queryFn: getScoringConfig,
    staleTime: 0,
    refetchOnWindowFocus: 'always',
  })
  const days = useQuery({ queryKey: ['match-days', resumeId], queryFn: () => getMatchDays(resumeId) })
  const activeId = days.data?.active_run_id ?? null
  // poll the running run (any resume: one match runs at a time); this call also marks a dead
  // run interrupted
  const active = useQuery({
    queryKey: ['match-run', activeId],
    queryFn: () => getMatchRun(activeId!),
    enabled: activeId !== null,
    refetchInterval: (q) => (!q.state.data || isActive(q.state.data.status) ? 2000 : false),
  })
  const activeStatus = active.data?.status
  useEffect(() => {
    if (activeStatus && !isActive(activeStatus)) qc.invalidateQueries({ queryKey: ['match-days', resumeId] })
  }, [activeStatus, resumeId, qc])

  const m = useMutation({
    mutationFn: () => startMatch(resumeId),
    onSuccess: (run) => {
      qc.invalidateQueries({ queryKey: ['match-days', resumeId] })
      navigate(`/resumes/${resumeId}/matches/${run.id}`)
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ['scoring-config'] }),
  })

  const running = active.data && isActive(active.data.status) ? active.data : null
  const cfgError = cfg.data && !cfg.data.ok ? cfg.data.error : null
  const disabled = m.isPending || !!running || !!cfgError || cfg.isLoading
  return (
    <Card title="Matches" aside="scored without an LLM, using scoring.yaml">
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={disabled}
          onClick={() => m.mutate()}
          className="rounded-md bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:bg-blue-300"
        >
          {m.isPending ? 'Starting…' : 'Find matching jobs'}
        </button>
        {running && (
          <span className="text-sm text-blue-800">
            <span className="mr-1.5 inline-block h-2 w-2 animate-pulse rounded-full bg-blue-600" />
            {running.resume_id === resumeId ? (
              <Link to={`/resumes/${resumeId}/matches/${running.id}`} className="hover:underline">
                Run {running.id}: {running.stage ?? running.status}
              </Link>
            ) : (
              `A match is running for ${running.resume_name ?? `resume ${running.resume_id}`} (run ${running.id}: ${running.stage ?? running.status})`
            )}
          </span>
        )}
      </div>
      {cfgError && <ErrorBox error={`scoring.yaml: ${cfgError}`} />}
      {m.error && <ErrorBox error={errorText(m.error)} />}
      {days.error && <ErrorBox error={days.error} />}

      {days.data && days.data.days.length > 0 && (
        <div className="mt-4 space-y-3">
          {days.data.days.map((d) => (
            <div key={d.match_day}>
              <div className="mb-1 flex items-baseline gap-2 text-sm">
                <span className="font-medium">{fmtDate(d.match_day)}</span>
                <span className="text-xs text-gray-500">
                  {d.new_today} new today
                  {d.result_run_id !== null && (
                    <>
                      {' · '}
                      <Link
                        to={`/resumes/${resumeId}/matches/${d.result_run_id}?view=new`}
                        className="text-blue-700 hover:underline"
                      >
                        see them
                      </Link>
                    </>
                  )}
                </span>
              </div>
              <ul className="divide-y rounded-md border">
                {d.runs.map((r) => (
                  <li key={r.id}>
                    <Link
                      to={`/resumes/${resumeId}/matches/${r.id}`}
                      className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5 text-sm hover:bg-gray-50"
                    >
                      <span className="w-16 whitespace-nowrap text-gray-600">{utcTime(r.created_at)}</span>
                      <ReasonBadge reason={r.reason} />
                      <StatusBadge run={r} />
                      {r.status === 'ok' && (
                        <span className="tabular-nums text-gray-700">
                          A {r.tier_a} · B {r.tier_b} · C {r.tier_c?.toLocaleString()} · {r.new_in_run} new in run
                        </span>
                      )}
                      {isActive(r.status) && <span className="text-blue-800">{r.stage ?? r.status}</span>}
                      {r.id === d.result_run_id && <Badge className="bg-emerald-50 text-emerald-700">day's result</Badge>}
                      <span className="ml-auto font-mono text-xs text-gray-400" title={r.config_hash}>
                        {r.config_hash.slice(0, 8)} · {fmtDuration(r.duration_s)}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
      {days.data && days.data.days.length === 0 && (
        <p className="mt-3 text-sm text-gray-500">
          No runs yet. A run scores every active job against this resume and lists tier A and B matches.
        </p>
      )}
    </Card>
  )
}

function Profile({ id }: { id: number }) {
  const [raw, setRaw] = useState(false)
  const q = useQuery({
    queryKey: ['resume', id],
    queryFn: () => api<ResumeProfile>(`/resumes/${id}`),
    // an extraction started elsewhere (or before navigating here) shows up when it finishes
    refetchInterval: (query) => (query.state.data?.status === 'extracting' ? 3000 : false),
  })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const p = q.data!
  const fileLink = (
    <a href={`/api/resumes/${p.id}/file`} target="_blank" rel="noreferrer" className="text-blue-700 hover:underline">
      {p.filename}
    </a>
  )
  if (!p.parsed) {
    return (
      <div className="space-y-4">
        <div>
          <h1 className="text-xl font-semibold">{p.filename}</h1>
          <p className="mt-1 flex flex-wrap items-center gap-x-1 text-xs text-gray-500">
            <TestToggle p={p} />
            {fileLink} · uploaded {ago(p.created_at)}
          </p>
        </div>
        {p.status === 'failed' && <ErrorBox error={p.error ?? 'Extraction failed'} />}
        {p.status === 'uploaded' && (
          <p className="text-sm text-gray-600">
            Stored and not extracted yet. Extraction sends the file to the model and takes about 20–30 seconds.
          </p>
        )}
        <ExtractButton p={p} />
      </div>
    )
  }
  const meta = (
    <p className="flex flex-wrap items-center gap-x-1 text-xs text-gray-500">
      <TestToggle p={p} />
      {fileLink} · {p.model} · {p.duration_s}s
      {p.input_tokens != null && (
        <span title="Output tokens include the model's hidden thinking">
          {` · ${p.input_tokens.toLocaleString()} in / ${p.output_tokens?.toLocaleString()} out tokens`}
          {p.reasoning_tokens ? ` (${p.reasoning_tokens.toLocaleString()} thinking)` : ''}
        </span>
      )}
      {p.cost_usd != null && ` · ~$${p.cost_usd.toFixed(4)}`}
      {p.extracted_at && ` · extracted ${ago(p.extracted_at)}`}
      {' · '}
      <a href={`/api/resumes/${p.id}`} target="_blank" rel="noreferrer" className="text-blue-700 hover:underline">
        JSON
      </a>
      {' · '}
      <button type="button" onClick={() => setRaw(!raw)} className="text-blue-700 hover:underline">
        {raw ? 'Hide' : 'Show'} raw output
      </button>
      <span className="ml-1">
        <ExtractButton p={p} />
      </span>
    </p>
  )
  const { facts, inferred } = p.parsed
  const ct = facts.contact
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">{ct.name ?? 'Unnamed'}</h1>
        <p className="text-sm text-gray-700">{inferred.headline}</p>
        <p className="mt-1 flex flex-wrap gap-x-3 text-xs text-gray-500">
          {[ct.email, ct.phone, fmtLocation(ct.location)].filter(Boolean).map((x) => (
            <span key={x}>{x}</span>
          ))}
          {ct.links.map((l) => (
            <a key={l.url} href={l.url.startsWith('http') ? l.url : `https://${l.url}`} target="_blank" rel="noreferrer" className="text-blue-700 hover:underline">
              {l.kind}
            </a>
          ))}
        </p>
        <div className="mt-1">{meta}</div>
        {p.status === 'failed' && <ErrorBox error={`Last extraction failed, showing the previous result. ${p.error ?? ''}`} />}
      </div>

      {raw && (
        <pre className="max-h-[32rem] overflow-auto rounded-lg border bg-gray-900 p-3 text-xs text-gray-100">
          {JSON.stringify({ parsed: p.parsed, computed: p.computed }, null, 2)}
        </pre>
      )}

      {p.status !== 'extracting' && <Matches resumeId={p.id} />}

      {facts.summary && (
        <Card title="Summary" aside="as written">
          <p className="text-sm text-gray-700">{facts.summary}</p>
        </Card>
      )}
      <Inferred inf={inferred} />
      {p.computed && <Computed c={p.computed} />}
      {facts.experience.length > 0 && <ExperienceCard facts={facts} />}
      {facts.skills.length > 0 && <Skills skills={facts.skills} c={p.computed} />}
      {facts.education.length > 0 && <EducationCard facts={facts} />}

      <div className="grid gap-4 lg:grid-cols-2">
        <ListCard
          title="Projects"
          items={facts.projects}
          render={(x) => ({
            head: x.url ? (
              <a href={x.url.startsWith('http') ? x.url : `https://${x.url}`} target="_blank" rel="noreferrer" className="text-blue-700 hover:underline">
                {x.name}
              </a>
            ) : (
              x.name
            ),
            meta: fmtRange(x.start, x.end),
            body: [x.description, x.technologies.length ? `(${x.technologies.join(', ')})` : ''].filter(Boolean).join(' '),
          })}
        />
        <ListCard
          title="Extracurriculars"
          items={facts.extracurriculars}
          render={(x) => ({
            head: (
              <>
                <Badge className="mr-1.5 bg-gray-100 text-gray-600">{label(x.kind)}</Badge>
                {[x.role, x.organization].filter(Boolean).join(' · ')}
              </>
            ),
            meta: fmtRange(x.start, x.end),
            body: x.description,
          })}
        />
        <ListCard
          title="Certifications"
          items={facts.certifications}
          render={(x) => ({ head: x.name, meta: [x.issuer, fmtPartial(x.date ?? null)].filter(Boolean).join(' · ') })}
        />
        <ListCard
          title="Awards"
          items={facts.awards}
          render={(x) => ({ head: x.title, meta: [x.issuer, fmtPartial(x.date ?? null)].filter(Boolean).join(' · '), body: x.description })}
        />
        <ListCard
          title="Publications"
          items={facts.publications}
          render={(x) => ({ head: x.title, meta: [x.venue, fmtPartial(x.date ?? null)].filter(Boolean).join(' · ') })}
        />
        {(facts.interests.length > 0 || facts.languages.length > 0) && (
          <Card title="Interests and languages">
            {facts.interests.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-1">
                {facts.interests.map((x) => (
                  <Badge key={x} className="bg-pink-50 text-pink-800">
                    {x}
                  </Badge>
                ))}
              </div>
            )}
            {facts.languages.length > 0 && (
              <p className="text-sm text-gray-700">
                {facts.languages.map((l) => (l.proficiency ? `${l.language} (${l.proficiency})` : l.language)).join(', ')}
              </p>
            )}
          </Card>
        )}
        <ListCard
          title="Other sections"
          items={facts.other_sections}
          render={(x) => ({ head: x.heading, body: <span className="whitespace-pre-line">{x.content}</span> })}
        />
      </div>
    </div>
  )
}

export default function Resumes() {
  const { id } = useParams()
  const activeId = id ? Number(id) : undefined
  return (
    <div className="mx-auto grid max-w-7xl gap-6 p-4 md:grid-cols-[17rem_minmax(0,1fr)]">
      <aside className="space-y-4">
        <Uploader />
        <ResumeList activeId={activeId} />
      </aside>
      <main>
        {activeId ? (
          <Profile id={activeId} />
        ) : (
          <p className="pt-6 text-sm text-gray-500">
            Upload a resume, then extract it to see what the model reads from it: the facts as written, its own judgement of
            seniority and target roles, and the numbers worked out from the dates.
          </p>
        )}
      </main>
    </div>
  )
}
