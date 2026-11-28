import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, send, type Facet, type Facets, type Job, type JobPage } from '../lib/api'
import { filtersToParams, paramsToFilters, type FilterMap } from '../lib/filters'
import { isNewSince, markAllSeen, visitBaseline } from '../lib/lastVisit'
import { useJobPatch } from '../lib/hooks'
import { ErrorBox, Loading, Pager, Snippet, StatusSelect, ago, fmtDate, fmtDateTime } from '../components/ui'

const PAGE_SIZE = 25

export default function Jobs() {
  const [sp, setSp] = useSearchParams()
  const filters = useMemo(() => paramsToFilters(sp), [sp])
  const page = Math.max(1, Number(sp.get('page') || 1))
  const [baseline, setBaseline] = useState<string | null>(() => visitBaseline())
  const [showFilters, setShowFilters] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)

  const setFilters = (next: FilterMap, keepPage = false) => {
    const p = filtersToParams(next)
    if (keepPage && page > 1) p.set('page', String(page))
    setSp(p)
  }
  // Built from the live URL (not this render's copy), so a delayed update such as the debounced
  // search box can't undo a filter clicked in the meantime.
  const patch = (k: string, v: string | string[] | null) => {
    const next = paramsToFilters(new URLSearchParams(window.location.search))
    if (v === null || v === '' || (Array.isArray(v) && !v.length)) delete next[k]
    else next[k] = v
    setSp(filtersToParams(next))
  }

  const qs = filtersToParams(filters)
  qs.set('page', String(page))
  qs.set('page_size', String(PAGE_SIZE))
  const jobs = useQuery({
    queryKey: ['jobs', qs.toString()],
    queryFn: () => api<JobPage>(`/jobs?${qs}`),
    placeholderData: keepPreviousData,
  })
  const facets = useQuery({ queryKey: ['facets'], queryFn: () => api<Facets>('/jobs/facets') })
  const newCount = useQuery({
    queryKey: ['jobs', 'new-count', baseline],
    queryFn: () => api<JobPage>(`/jobs?page_size=1&seen_after=${encodeURIComponent(baseline!)}`),
    enabled: baseline !== null,
  })

  const qc = useQueryClient()
  const save = useMutation({
    mutationFn: (name: string) => send('POST', '/saved-searches', { name, filters }),
    onSuccess: (_, name) => {
      setNotice(`Saved search “${name}”.`)
      qc.invalidateQueries({ queryKey: ['saved-searches'] })
    },
    onError: (e) => setNotice(String(e instanceof Error ? e.message : e)),
  })

  const onlyNew = baseline !== null && filters.seen_after === baseline
  const filterCount = Object.keys(filters).filter((k) => !['sort', 'order'].includes(k)).length

  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-4 p-4 md:flex-row">
      <aside className={`${showFilters ? 'block' : 'hidden'} w-full shrink-0 md:block md:w-64`}>
        <FilterPanel filters={filters} facets={facets.data} patch={patch} />
        {filterCount > 0 && (
          <button className="mt-3 text-sm text-blue-700 hover:underline" onClick={() => setFilters({})}>
            Clear all filters
          </button>
        )}
      </aside>

      <main className="min-w-0 flex-1">
        <SearchBox value={(filters.q as string) ?? ''} onChange={(v) => patch('q', v)} />

        {baseline !== null && (newCount.data?.total ?? 0) > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-2 rounded border border-blue-200 bg-blue-50 px-3 py-2 text-sm">
            <span className="h-2 w-2 rounded-full bg-blue-600" aria-hidden />
            <span>
              <b>{newCount.data!.total.toLocaleString()}</b> new jobs since your last visit ({fmtDateTime(baseline)})
            </span>
            <button
              className="ml-auto rounded bg-white px-2 py-0.5 text-blue-700 ring-1 ring-blue-200"
              onClick={() => patch('seen_after', onlyNew ? null : baseline)}
            >
              {onlyNew ? 'Show all' : 'Show only new'}
            </button>
            <button
              className="rounded px-2 py-0.5 text-blue-700 hover:underline"
              onClick={() => {
                const now = markAllSeen()
                setBaseline(now)
                if (onlyNew) patch('seen_after', null)
              }}
            >
              Mark all seen
            </button>
          </div>
        )}
        {baseline === null && (
          <p className="mt-3 text-xs text-gray-500">
            First visit: jobs that appear after today will be marked new on your next visit.
          </p>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <button className="rounded border bg-white px-2 py-1 md:hidden" onClick={() => setShowFilters((s) => !s)}>
            Filters{filterCount ? ` (${filterCount})` : ''}
          </button>
          <span className="text-gray-700" data-testid="job-total">
            {jobs.data ? `${jobs.data.total.toLocaleString()} jobs` : '…'}
            {jobs.isFetching && jobs.data ? ' · updating…' : ''}
          </span>
          <span className="ml-auto flex flex-wrap items-center gap-2">
            <SortSelect filters={filters} onChange={setFilters} />
            <button
              className="rounded border bg-white px-2 py-1"
              onClick={() => {
                const name = window.prompt('Name this search')
                if (name?.trim()) save.mutate(name.trim())
              }}
            >
              Save search
            </button>
            <a className="rounded border bg-white px-2 py-1" href={`/api/export?${filtersToParams(filters)}`}>
              Export CSV
            </a>
          </span>
        </div>
        {notice && (
          <p className="mt-2 text-sm text-gray-700" role="status">
            {notice}{' '}
            <button className="text-gray-400" onClick={() => setNotice(null)} aria-label="Dismiss">
              ×
            </button>
          </p>
        )}

        {jobs.error ? (
          <ErrorBox error={jobs.error} />
        ) : !jobs.data ? (
          <Loading />
        ) : jobs.data.items.length === 0 ? (
          <p className="mt-8 text-center text-sm text-gray-500">No jobs match these filters.</p>
        ) : (
          <ul className="mt-3 divide-y rounded border bg-white">
            {jobs.data.items.map((j) => (
              <JobRow key={j.id} job={j} isNew={isNewSince(j.first_seen_at, baseline)} />
            ))}
          </ul>
        )}
        {jobs.data && (
          <Pager
            page={page}
            pageSize={PAGE_SIZE}
            total={jobs.data.total}
            onPage={(p) => {
              const next = filtersToParams(filters)
              next.set('page', String(p))
              setSp(next)
              window.scrollTo({ top: 0 })
            }}
          />
        )}
      </main>
    </div>
  )
}

function JobRow({ job: j, isNew }: { job: Job; isNew: boolean }) {
  const patch = useJobPatch()
  const where = j.location_raw ?? ([j.city, j.state, j.country].filter(Boolean).join(', ') || null)
  return (
    <li className="flex gap-3 px-3 py-3 hover:bg-gray-50">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-2">
          {isNew && (
            <span className="rounded bg-blue-600 px-1.5 text-[10px] font-semibold uppercase text-white">new</span>
          )}
          <Link to={`/jobs/${j.id}`} className="font-medium text-gray-900 hover:text-blue-700 hover:underline">
            {j.role_title ?? <i className="text-gray-400">untitled</i>}
          </Link>
          {!j.is_active && <span className="text-xs text-rose-700">closed</span>}
        </div>
        <div className="mt-0.5 flex flex-wrap gap-x-3 text-sm text-gray-600">
          <span className="font-medium text-gray-800">{j.company_name}</span>
          {where && <span>{where}</span>}
          {j.workplace_type && <span className="capitalize">{j.workplace_type}</span>}
          {j.experience_raw && <span>{j.experience_raw}</span>}
          {j.salary_raw && <span className="text-emerald-700">{j.salary_raw}</span>}
        </div>
        {j.snippet && <Snippet text={j.snippet} />}
        <div className="mt-1 text-xs text-gray-500">
          {j.posted_date ? `Posted ${fmtDate(j.posted_date)}` : 'Posting date not stated'} · first seen{' '}
          {ago(j.first_seen_at)}
          {j.closing_date && ` · closes ${fmtDate(j.closing_date)}`}
        </div>
      </div>
      <div className="flex shrink-0 flex-col items-end gap-2">
        <StatusSelect
          value={j.track_status}
          disabled={patch.isPending}
          onChange={(s) => patch.mutate({ id: j.id, patch: { track_status: s } })}
        />
        {j.apply_url && (
          <a href={j.apply_url} target="_blank" rel="noreferrer noopener" className="text-xs text-blue-700 hover:underline">
            Apply ↗
          </a>
        )}
      </div>
    </li>
  )
}

function SearchBox({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [text, setText] = useState(value)
  const [synced, setSynced] = useState(value)
  if (synced !== value) {
    // the URL changed from elsewhere (clear filters, saved search, back button)
    setSynced(value)
    setText(value)
  }
  useEffect(() => {
    if (text === value) return
    const t = setTimeout(() => onChange(text.trim()), 350)
    return () => clearTimeout(t)
  }, [text]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div>
      <input
        type="search"
        aria-label="Search jobs"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder='Search titles and descriptions: python backend · "data engineer" · -senior · java OR kotlin'
        className="w-full rounded border bg-white px-3 py-2 text-sm shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
      />
    </div>
  )
}

const SORTS: [string, string][] = [
  ['', 'Best match / newest'],
  ['posted', 'Posted date'],
  ['first_seen', 'First seen'],
  ['closing', 'Closing date'],
  ['company', 'Company'],
  ['title', 'Title'],
]

function SortSelect({ filters, onChange }: { filters: FilterMap; onChange: (f: FilterMap) => void }) {
  const sort = (filters.sort as string) ?? ''
  const order = (filters.order as string) ?? 'desc'
  return (
    <span className="flex items-center gap-1">
      <select
        aria-label="Sort by"
        className="rounded border bg-white px-2 py-1"
        value={sort}
        onChange={(e) => {
          const next = { ...filters }
          if (e.target.value) next.sort = e.target.value
          else delete next.sort
          onChange(next)
        }}
      >
        {SORTS.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
      {sort && (
        <button
          className="rounded border bg-white px-2 py-1"
          aria-label="Toggle sort order"
          onClick={() => onChange({ ...filters, order: order === 'desc' ? 'asc' : 'desc' })}
        >
          {order === 'desc' ? '↓' : '↑'}
        </button>
      )}
    </span>
  )
}

// ---------------------------------------------------------------- filter panel

function FilterPanel({
  filters,
  facets,
  patch,
}: {
  filters: FilterMap
  facets: Facets | undefined
  patch: (k: string, v: string | string[] | null) => void
}) {
  const list = (k: string) => (filters[k] as string[] | undefined) ?? []
  return (
    <div className="space-y-4 rounded border bg-white p-3 text-sm">
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={filters.profile === 'true'}
          onChange={(e) => patch('profile', e.target.checked ? 'true' : null)}
        />
        <span>
          Match my profile <span className="text-xs text-gray-500">(config.yaml)</span>
        </span>
      </label>

      <Section title="Tracking">
        <Checks k="status" facet={facets?.status} selected={list('status')} patch={patch} />
      </Section>
      <Section title="Country">
        <Checks k="country" facet={facets?.country} selected={list('country')} patch={patch} limit={6} unknown />
      </Section>
      <Section title="City">
        <Tags k="city" values={list('city')} patch={patch} suggestions={facets?.city} placeholder="Add city…" />
      </Section>
      <Section title="Workplace">
        <Checks k="workplace" facet={facets?.workplace} selected={list('workplace')} patch={patch} />
      </Section>
      <Section title="Posted">
        <select
          aria-label="Posted within"
          className="w-full rounded border px-2 py-1"
          value={(filters.posted_within_days as string) ?? ''}
          onChange={(e) => patch('posted_within_days', e.target.value || null)}
        >
          <option value="">Any time (incl. not stated)</option>
          {[1, 3, 7, 14, 30, 60].map((d) => (
            <option key={d} value={d}>
              Last {d} day{d > 1 ? 's' : ''}
            </option>
          ))}
        </select>
      </Section>
      <Section title="My experience (years)">
        <input
          type="number"
          min={0}
          step={1}
          aria-label="My experience in years"
          className="w-full rounded border px-2 py-1"
          value={(filters.experience as string) ?? ''}
          onChange={(e) => patch('experience', e.target.value || null)}
        />
        <p className="mt-1 text-xs text-gray-500">Jobs that don’t state experience are kept.</p>
      </Section>
      <Section title="Company">
        <Tags k="company" values={list('company')} patch={patch} suggestions={facets?.company} placeholder="Add company…" strict />
      </Section>
      <Section title="Exclude title words">
        <Tags k="exclude" values={list('exclude')} patch={patch} placeholder="e.g. intern" />
      </Section>
      <Section title="Type">
        <Checks k="employment_type" facet={facets?.employment_type} selected={list('employment_type')} patch={patch} />
      </Section>
      <Section title="Source platform" collapsed>
        <Checks k="platform" facet={facets?.platform} selected={list('platform')} patch={patch} limit={20} />
      </Section>
      <Section title="More">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={filters.has_salary === 'true'}
            onChange={(e) => patch('has_salary', e.target.checked ? 'true' : null)}
          />
          Salary stated
        </label>
        <label className="mt-1 flex items-center gap-2">
          <input
            type="checkbox"
            checked={filters.include_closed === 'true'}
            onChange={(e) => patch('include_closed', e.target.checked ? 'true' : null)}
          />
          Include closed jobs
        </label>
      </Section>
    </div>
  )
}

function Section({ title, children, collapsed }: { title: string; children: ReactNode; collapsed?: boolean }) {
  return (
    <details open={!collapsed}>
      <summary className="cursor-pointer select-none text-xs font-semibold uppercase tracking-wide text-gray-500">
        {title}
      </summary>
      <div className="mt-2">{children}</div>
    </details>
  )
}

function Checks({
  k,
  facet,
  selected,
  patch,
  limit = 8,
  unknown,
}: {
  k: string
  facet: Facet[] | undefined
  selected: string[]
  patch: (k: string, v: string[] | null) => void
  limit?: number
  unknown?: boolean
}) {
  const [all, setAll] = useState(false)
  if (!facet) return <p className="text-xs text-gray-400">…</p>
  const items = facet
    .filter((f) => f.value !== null || unknown)
    .map((f) => ({ value: f.value ?? 'unknown', label: f.value ?? 'Not stated', count: f.count }))
  // selected values always stay visible
  const shown = all ? items : items.filter((x, i) => i < limit || selected.includes(x.value))
  const toggle = (v: string) =>
    patch(k, selected.includes(v) ? selected.filter((x) => x !== v) : [...selected, v])
  return (
    <div className="space-y-0.5">
      {shown.map((x) => (
        <label key={x.value} className="flex items-center gap-2">
          <input type="checkbox" checked={selected.includes(x.value)} onChange={() => toggle(x.value)} />
          <span className={`flex-1 truncate ${x.value === 'unknown' ? 'italic text-gray-500' : ''}`}>{x.label}</span>
          <span className="text-xs tabular-nums text-gray-400">{x.count.toLocaleString()}</span>
        </label>
      ))}
      {items.length > shown.length && (
        <button className="text-xs text-blue-700" onClick={() => setAll(true)}>
          Show {items.length - shown.length} more
        </button>
      )}
    </div>
  )
}

function Tags({
  k,
  values,
  patch,
  suggestions,
  placeholder,
  strict,
}: {
  k: string
  values: string[]
  patch: (k: string, v: string[] | null) => void
  suggestions?: Facet[]
  placeholder: string
  strict?: boolean // only accept a suggested value (exact company names)
}) {
  const [text, setText] = useState('')
  const options = (suggestions ?? []).filter((s) => s.value !== null) as { value: string; count: number }[]
  const add = () => {
    const t = text.trim()
    if (!t) return
    const match = options.find((o) => o.value.toLowerCase() === t.toLowerCase())
    if (strict && !match) return
    const v = match?.value ?? t
    if (!values.includes(v)) patch(k, [...values, v])
    setText('')
  }
  const listId = `dl-${k}`
  return (
    <div>
      <div className="flex flex-wrap gap-1">
        {values.map((v) => (
          <span key={v} className="flex items-center gap-1 rounded bg-gray-100 px-1.5 py-0.5 text-xs">
            {v}
            <button aria-label={`Remove ${v}`} onClick={() => patch(k, values.filter((x) => x !== v))}>
              ×
            </button>
          </span>
        ))}
      </div>
      <input
        className="mt-1 w-full rounded border px-2 py-1"
        list={options.length ? listId : undefined}
        placeholder={placeholder}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault()
            add()
          }
        }}
        onBlur={add}
      />
      {options.length > 0 && (
        <datalist id={listId}>
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.count} jobs
            </option>
          ))}
        </datalist>
      )}
    </div>
  )
}
