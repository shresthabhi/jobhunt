// Jobs-page filters live in the URL (shareable, back-button friendly). Saved searches store the
// same key/value map, so "run a saved search" is just navigating to /?<its params>.

export const LIST_KEYS = [
  'company',
  'platform',
  'country',
  'city',
  'workplace',
  'employment_type',
  'status',
  'exclude',
] as const
export const SCALAR_KEYS = [
  'q',
  'posted_within_days',
  'experience',
  'has_salary',
  'include_closed',
  'profile',
  'seen_after',
  'run_id',
  'sort',
  'order',
] as const

export type FilterMap = Record<string, string | string[]>

/** URLSearchParams -> plain map (list keys always arrays). Paging is not part of a search. */
export function paramsToFilters(sp: URLSearchParams): FilterMap {
  const out: FilterMap = {}
  for (const k of LIST_KEYS) {
    const v = sp.getAll(k).filter(Boolean)
    if (v.length) out[k] = v
  }
  for (const k of SCALAR_KEYS) {
    const v = sp.get(k)
    if (v) out[k] = v
  }
  return out
}

export function filtersToParams(f: FilterMap): URLSearchParams {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(f)) {
    if (Array.isArray(v)) v.filter(Boolean).forEach((x) => sp.append(k, x))
    else if (v) sp.set(k, v)
  }
  return sp
}

const LABELS: Record<string, string> = {
  q: 'search',
  posted_within_days: 'posted within (days)',
  experience: 'my experience (yrs)',
  has_salary: 'salary stated',
  include_closed: 'include closed',
  profile: 'my profile',
  seen_after: 'new since',
  run_id: 'new in run',
  employment_type: 'type',
}

export function describeFilters(f: FilterMap): string {
  const parts = Object.entries(f)
    .filter(([k]) => k !== 'sort' && k !== 'order')
    .map(([k, v]) => `${LABELS[k] ?? k}: ${Array.isArray(v) ? v.join(', ') : v}`)
  return parts.join(' · ') || 'all jobs'
}
