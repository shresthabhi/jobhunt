import { api, send } from './api'
import { utc } from './lastVisit'

export type MatchStatus = 'queued' | 'running' | 'ok' | 'failed'
export type Tier = 'A' | 'B' | 'C'

export type MatchRunSummary = {
  id: number
  resume_id: number
  match_day: string
  reason: string // manual / config_change
  status: MatchStatus
  stage: string | null
  error: string | null
  active_jobs: number | null
  shortlisted: number | null
  tier_a: number | null
  tier_b: number | null
  tier_c: number | null
  new_in_run: number | null
  new_in_day: number | null
  config_hash: string
  created_at: string
  finished_at: string | null
  duration_s: number | null
}

export type MatchRun = MatchRunSummary & {
  embedding_model: string
  resume_schema_version: number | null
  resume_extracted_at: string | null
  started_at: string | null
  resume_name: string | null
  config: { hash: string; body: unknown; raw_text: string; is_current: boolean }
}

export type MatchDay = {
  match_day: string
  result_run_id: number | null // the day's latest ok run
  new_today: number
  runs: MatchRunSummary[]
}

export type MatchDays = { active_run_id: number | null; days: MatchDay[] }

export type MatchResult = {
  run_id: number
  job_id: number
  tier: Tier
  score: number
  title_score: number
  title_overlap: number
  title_emb: number
  matched_resume_title: string
  req_score: number
  req_keyword: number | null
  req_embedding: number | null
  no_description: boolean
  skills_matched: string[]
  skills_missing: string[]
  exp_score: number
  exp_min: number | null
  exp_max: number | null
  exp_source: 'stated' | 'description' | 'title_level' | 'similar_titles' | 'unknown'
  recency_score: number
  age_days: number | null
  new_in_run: boolean
  new_in_day: boolean
  company_name: string
  role_title: string | null
  location_raw: string | null
  workplace_type: string | null
  sort_date: string | null
  apply_url: string | null
}

export type MatchNewItem = MatchResult & { first_matched_at: string }

export type Paged<T> = { total: number; page: number; page_size: number; items: T[] }

export type ScoringConfigStatus = { ok: true; hash: string } | { ok: false; error: string }

export type ResultFilters = { tiers: Tier[]; newInRun: boolean; remote: boolean; page: number }

export const PAGE_SIZE = 100

export const isActive = (s: MatchStatus) => s === 'queued' || s === 'running'

/** "409: a match is already running: ..." -> "a match is already running: ...". Only the
 * status prefix (up to the first ": ") is removed; the detail may contain ": " itself. */
export function errorText(e: unknown): string {
  const msg = e instanceof Error ? e.message : String(e)
  const i = msg.indexOf(': ')
  return i >= 0 && /^\d{3}$/.test(msg.slice(0, i)) ? msg.slice(i + 2) : msg
}

export const startMatch = (resumeId: number) => send<MatchRun>('POST', `/resumes/${resumeId}/matches`)
export const getMatchDays = (resumeId: number) => api<MatchDays>(`/resumes/${resumeId}/matches`)
export const getMatchRun = (runId: number) => api<MatchRun>(`/matches/${runId}`)
export const getScoringConfig = () => api<ScoringConfigStatus>('/scoring-config')

export function getMatchResults(runId: number, f: ResultFilters) {
  const p = new URLSearchParams()
  for (const t of f.tiers) p.append('tier', t)
  if (f.newInRun) p.set('new', 'run')
  if (f.remote) p.set('remote', 'true')
  p.set('page', String(f.page))
  p.set('page_size', String(PAGE_SIZE))
  return api<Paged<MatchResult>>(`/matches/${runId}/results?${p}`)
}

/** Download link for every result matching the filters (no paging), as CSV. */
export function matchResultsCsvUrl(runId: number, f: Omit<ResultFilters, 'page'>) {
  const p = new URLSearchParams()
  for (const t of f.tiers) p.append('tier', t)
  if (f.newInRun) p.set('new', 'run')
  if (f.remote) p.set('remote', 'true')
  return `/api/matches/${runId}/results.csv?${p}`
}

/** Download link for the "New today" list, as CSV. */
export function newOnDayCsvUrl(resumeId: number, day: string, remote: boolean) {
  const p = new URLSearchParams({ day })
  if (remote) p.set('remote', 'true')
  return `/api/resumes/${resumeId}/new.csv?${p}`
}

export function getNewOnDay(resumeId: number, day: string, f: { remote: boolean; page: number }) {
  const p = new URLSearchParams({ day, page: String(f.page), page_size: String(PAGE_SIZE) })
  if (f.remote) p.set('remote', 'true')
  return api<Paged<MatchNewItem> & { day: string }>(`/resumes/${resumeId}/new?${p}`)
}

export const fmtDuration = (s: number | null) =>
  s == null ? '—' : s < 90 ? `${Math.round(s)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`

/** Local time of day for a UTC timestamp, e.g. "14:05". */
export const utcTime = (d: string) => utc(d).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
