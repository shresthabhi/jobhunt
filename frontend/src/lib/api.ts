export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!res.ok) {
    let detail = await res.text()
    try {
      const j = JSON.parse(detail)
      detail = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch {
      /* not JSON */
    }
    throw new Error(`${res.status}: ${detail}`)
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

export const send = <T>(method: string, path: string, body?: unknown) =>
  api<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) })

export type Health = { status: string; companies: number; jobs: number; active_jobs: number }

export type Company = {
  id: number
  name: string
  slug: string
  sector: string | null
  website: string | null
  careers_url: string | null
  csv_platform: string | null
  detected_platform: string | null
  board_token: string | null
  api_endpoint: string | null
  adapter_tag: string | null
  status: string | null
  error: string | null
  correction: string | null
  evidence: string | null
  checked_at: string | null
  last_run_at: string | null
  last_success_at: string | null
  last_job_count: number | null
  active_jobs: number | null
  last_note: string | null
}

export type RunError = {
  id: number
  run_id: number
  company_name: string | null
  url: string | null
  error: string
  created_at: string
}

export type CompanyDetail = Company & { recent_errors: RunError[] }

export type Job = {
  id: number
  company_id: number
  company_name: string
  job_id: string
  role_title: string | null
  department: string | null
  team: string | null
  posted_date: string | null
  closing_date: string | null
  location_raw: string | null
  city: string | null
  state: string | null
  country: string | null
  workplace_type: string | null
  employment_type: string | null
  experience_raw: string | null
  experience_min_years: number | null
  experience_max_years: number | null
  salary_raw: string | null
  salary_min: number | null
  salary_max: number | null
  salary_currency: string | null
  salary_period: string | null
  apply_url: string | null
  source_platform: string | null
  first_seen_at: string
  last_seen_at: string
  is_active: boolean
  updated_at: string | null
  edited_date: string | null
  snippet: string | null
}

export type JobEvent = {
  kind: 'opened' | 'edited' | 'closed' | 'reopened'
  created_at: string
  run_id: number
  changes: Record<string, [string | null, string | null]> | null
}

export type JobDetail = Job & {
  posted_date_raw: string | null
  closing_date_raw: string | null
  description_text: string | null
  description_html: string | null
  source_url: string | null
  files_dir: string | null
  attachments: { url?: string; file?: string; error?: string }[] | null
  files: { name: string; size: number }[]
  company_careers_url: string | null
  company_sector: string | null
}

export type JobPage = { items: Job[]; total: number; page: number; page_size: number }

export type Facet = { value: string | null; count: number }
export type Facets = Record<
  'country' | 'city' | 'workplace' | 'employment_type' | 'platform' | 'company',
  Facet[]
>

export type Run = {
  id: number
  kind: string
  trigger: string
  scope: string | null
  started_at: string
  finished_at: string | null
  status: string
  companies_attempted: number
  companies_ok: number
  companies_failed: number
  jobs_seen: number
  jobs_new: number
  jobs_updated: number
  jobs_closed: number
}
export type RunDetail = Run & { errors: RunError[] }

export type ScrapeStatus = {
  running: boolean
  pid: number | null
  started_at: string | null
  run: Run | null
  log_file: string | null
  message: string | null
}

export type Schedule = {
  enabled: boolean
  window_start: string | null
  window_end: string | null
  chunk_minutes: number | null
  timezone: string | null
  next_run_at: string | null
  due_now: number
  due_minutes: number
  skipped: Record<string, number>
  next_up: { name: string; reason: string; lane: string }[]
  lanes: Record<string, number>
}

export type LiveRunning = {
  company: string
  adapter: string | null
  platform: string | null
  started_at: string
  stage: string | null
  requests: number
  cache_hits: number
  last_url: string | null
  last_status: number | null
  last_request_at: string | null
  activity: string | null
  activity_at: string | null
}

export type LiveDone = {
  company: string
  adapter: string | null
  platform?: string | null
  status: string // OK / FAILED / BLOCKED / NO_ADAPTER / DEFERRED
  jobs: number | null
  new: number | null
  updated: number | null
  unchanged: number | null
  reactivated?: number | null
  closed: number | null
  closing_skipped?: string | null
  error: string | null
  note?: string | null
  duration_s?: number | null
  requests?: number | null
  finished_at: string
}

export type LiveState = {
  run_id: number
  source: 'live' | 'log'
  pid?: number
  command?: string
  trigger?: string
  scope?: string | null
  concurrency?: number
  phase?: string
  phase_detail?: string | null
  started_at: string
  updated_at?: string
  finished_at?: string | null
  stale?: boolean
  total: number | null
  running: Record<string, LiveRunning>
  done: LiveDone[]
}

export type LiveResponse = {
  run: Run | null
  source: 'live' | 'log' | 'none'
  state: LiveState | null
  running: boolean
  api_child_pid: number | null
}

export type Named = { name: string; jobs: number }
export type Breakdown = { name: string; total: number; counts: Record<string, number> }
export type Analytics = {
  generated_at: string
  data_as_of: string | null
  as_of_date: string
  country: string | null
  posted_from: string | null
  posted_to: string | null
  exclude_top: number
  excluded_companies: string[]
  jobs: number
  companies_with_jobs: number
  jobs_dated: number
  undated_excluded: number
  coverage: { status: string; companies: string[] }[]
  categories: Named[]
  concentration: { company: string; jobs: number; cum_pct: number }[]
  concentration_rest: number
  levels: Named[]
  level_basis: Named[]
  level_by_category: Breakdown[]
  age: Named[]
  by_month: Named[]
  age_by_category: Breakdown[]
  undated_by_company: Named[]
}

// ---------------------------------------------------------------- /analytics/scrape

export type Pct = {
  n: number
  mean: number | null
  p50: number | null
  p80: number | null
  p90: number | null
  p95: number | null
  p99: number | null
  max: number | null
}
export const TRANSITIONS = ['stayed_ok', 'recovered', 'new_ok', 'new_failed', 'regressed', 'still_failing'] as const
export type Transition = (typeof TRANSITIONS)[number]
export type HealthDay = {
  date: string
  runs: number
  attempted: number
  ok: number
  failed: number
  blocked: number
  new_companies: number
  jobs_new: number
  transitions: Record<Transition, number>
  duration_ok: Pct
  duration_failed: Pct
  duration_unknown: number
}
export type HealthCell = { status: string; duration_s: number | null; jobs: number | null; attempts: number }
export const VERDICTS = ['regressed', 'flaky', 'recovered', 'new', 'still_failing', 'healthy'] as const
export type Verdict = (typeof VERDICTS)[number]
export type CompanyHealth = {
  id: number
  name: string
  adapter: string | null
  category: Verdict
  flags: string[]
  baseline_status: string | null
  latest_status: string
  latest_at: string
  history: (HealthCell | null)[]
  ok_days: number
  attempted_days: number
  flips: number
  streak_status: 'OK' | 'failed'
  streak_days: number
  first_attempt: string
  latest_duration_s: number | null
  median_duration_s: number | null
  latest_jobs: number | null
  median_jobs: number | null
  latest_error: string | null
}
export type ScrapeHealth = {
  generated_at: string
  timezone: string
  full_runs_only: boolean
  window_days: number
  window_start: string
  latest_day: string | null
  days: HealthDay[]
  categories: Record<Verdict, number>
  companies: CompanyHealth[]
  with_adapter: number
  not_in_window: { id: number; name: string; adapter: string; last_attempt: string | null; last_status: string | null }[]
  paused: number
  missing_text: { id: number; name: string; open_jobs: number; without_text: number; paused: string | null }[]
}
