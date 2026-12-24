import type { ReactNode } from 'react'
import { utc } from '../lib/lastVisit'

export function Badge({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <span className={`inline-block rounded px-1.5 py-0.5 text-xs ${className}`}>{children}</span>
}

export function Loading({ label = 'Loading…' }: { label?: string }) {
  return <p className="p-6 text-sm text-gray-500">{label}</p>
}

export function ErrorBox({ error }: { error: unknown }) {
  return (
    <p className="m-4 rounded border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">
      {error instanceof Error ? error.message : String(error)}
    </p>
  )
}

/** Search snippet: matches arrive wrapped in ⟦ ⟧ in plain text; render them as <mark> safely. */
export function Snippet({ text }: { text: string }) {
  const parts = text.split(/(⟦[^⟧]*⟧)/g)
  return (
    <p className="mt-1 line-clamp-2 text-xs text-gray-600">
      {parts.map((p, i) =>
        p.startsWith('⟦') ? (
          <mark key={i} className="rounded bg-yellow-100 px-0.5 text-gray-900">
            {p.slice(1, -1)}
          </mark>
        ) : (
          <span key={i}>{p.replace(/\s+/g, ' ')}</span>
        ),
      )}
    </p>
  )
}

/** Date-only values ("2026-11-27") are shown as stated; never shifted by timezone. */
export function fmtDate(d: string | null): string | null {
  if (!d) return null
  const [y, m, day] = d.split('-').map(Number)
  return new Date(y, m - 1, day).toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })
}

export function fmtDateTime(d: string | null): string {
  return d ? utc(d).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '—'
}

export function ago(d: string): string {
  const s = (Date.now() - utc(d).getTime()) / 1000
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m ago`
  if (s < 86400) return `${Math.round(s / 3600)}h ago`
  return `${Math.round(s / 86400)}d ago`
}

export function Pager({
  page,
  pageSize,
  total,
  onPage,
}: {
  page: number
  pageSize: number
  total: number
  onPage: (p: number) => void
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize))
  if (pages <= 1) return null
  const btn = 'rounded border bg-white px-3 py-1 text-sm disabled:opacity-40'
  return (
    <nav className="flex items-center justify-center gap-2 py-4" aria-label="Pagination">
      <button className={btn} disabled={page <= 1} onClick={() => onPage(page - 1)}>
        ← Prev
      </button>
      <span className="text-sm text-gray-600">
        Page {page} of {pages.toLocaleString()}
      </span>
      <button className={btn} disabled={page >= pages} onClick={() => onPage(page + 1)}>
        Next →
      </button>
    </nav>
  )
}

/** A value from the source, or an explicit "not stated" (we never fill gaps). */
export function Field({ label, value }: { label: string; value: ReactNode }) {
  const empty = value === null || value === undefined || value === ''
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-gray-500">{label}</dt>
      <dd className={empty ? 'text-sm text-gray-400 italic' : 'text-sm'}>{empty ? 'not stated' : value}</dd>
    </div>
  )
}

export function Card({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="rounded-lg border bg-white p-4">
      <div className="mb-3 flex items-baseline gap-2">
        <h2 className="text-sm font-semibold text-gray-800">{title}</h2>
        {aside && <span className="ml-auto text-xs text-gray-500">{aside}</span>}
      </div>
      {children}
    </section>
  )
}

export function Stat({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="rounded-md bg-gray-50 px-3 py-2">
      <div className="text-xs text-gray-500">{label}</div>
      <div className="text-lg font-semibold">{value ?? '—'}</div>
    </div>
  )
}

/** "Remote" badge for jobs whose workplace_type is exactly 'remote'; nothing otherwise. */
/** The employer edited the posting while it was open. Closed jobs don't show it. */
export function UpdatedBadge({ job }: { job: { edited_date: string | null; is_active: boolean } }) {
  if (!job.edited_date || !job.is_active) return null
  return <Badge className="bg-amber-100 font-medium text-amber-800">Updated {fmtDate(job.edited_date)}</Badge>
}

export function RemoteBadge({ workplace }: { workplace: string | null | undefined }) {
  if (workplace !== 'remote') return null
  return <Badge className="bg-teal-100 font-medium text-teal-800">Remote</Badge>
}
