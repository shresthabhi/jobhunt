import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import DOMPurify from 'dompurify'
import { api, type JobDetail as JobDetailT } from '../lib/api'
import { useJobPatch } from '../lib/hooks'
import { ErrorBox, Field, Loading, StatusSelect, fmtDate, fmtDateTime } from '../components/ui'

DOMPurify.addHook('afterSanitizeAttributes', (node) => {
  if (node.tagName === 'A') {
    node.setAttribute('target', '_blank')
    node.setAttribute('rel', 'noopener noreferrer')
  }
})

// Scraped HTML: keep formatting only. No scripts, styles, forms, iframes, images or inline handlers.
function sanitize(html: string): string {
  return DOMPurify.sanitize(html, {
    ALLOWED_TAGS: ['p', 'br', 'ul', 'ol', 'li', 'b', 'strong', 'i', 'em', 'u', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
      'a', 'blockquote', 'pre', 'code', 'table', 'thead', 'tbody', 'tr', 'td', 'th', 'div', 'span', 'hr', 'sub', 'sup'],
    ALLOWED_ATTR: ['href'],
    ALLOWED_URI_REGEXP: /^(?:https?:|mailto:)/i,
  })
}

function fmtSize(n: number) {
  return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`
}

export default function JobDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { data: job, error, isLoading } = useQuery({
    queryKey: ['job', Number(id)],
    queryFn: () => api<JobDetailT>(`/jobs/${id}`),
  })
  const rawHtml = job?.description_html ?? null
  const html = useMemo(() => (rawHtml ? sanitize(rawHtml) : null), [rawHtml])

  if (isLoading) return <Loading />
  if (error) return <ErrorBox error={error} />
  if (!job) return null

  const experience =
    job.experience_raw ??
    (job.experience_min_years !== null || job.experience_max_years !== null
      ? `${job.experience_min_years ?? '?'}–${job.experience_max_years ?? '?'} years`
      : null)
  const posted = job.posted_date ? fmtDate(job.posted_date) : job.posted_date_raw ? `“${job.posted_date_raw}” (as written)` : null
  const closing = job.closing_date ? fmtDate(job.closing_date) : job.closing_date_raw ? `“${job.closing_date_raw}” (as written)` : null

  return (
    <div className="mx-auto max-w-6xl p-4">
      <button onClick={() => navigate(-1)} className="text-sm text-blue-700 hover:underline">
        ← Back
      </button>
      <div className="mt-2 grid gap-6 lg:grid-cols-[1fr_20rem]">
        <article className="min-w-0">
          <h1 className="text-2xl font-semibold">{job.role_title ?? <i className="text-gray-400">untitled</i>}</h1>
          <p className="mt-1 text-gray-700">
            <Link to={`/?company=${encodeURIComponent(job.company_name)}`} className="font-medium hover:underline">
              {job.company_name}
            </Link>
            {job.location_raw && <> · {job.location_raw}</>}
            {!job.is_active && <span className="ml-2 rounded bg-rose-100 px-1.5 text-xs text-rose-800">closed</span>}
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            {job.apply_url && (
              <a
                href={job.apply_url}
                target="_blank"
                rel="noreferrer noopener"
                className="rounded bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700"
              >
                Apply on company site ↗
              </a>
            )}
            {job.source_url && job.source_url !== job.apply_url && (
              <a href={job.source_url} target="_blank" rel="noreferrer noopener" className="rounded border bg-white px-3 py-1.5 text-sm">
                Source ↗
              </a>
            )}
          </div>

          <dl className="mt-5 grid grid-cols-2 gap-x-6 gap-y-3 rounded border bg-white p-4 sm:grid-cols-3">
            <Field label="Posted" value={posted} />
            <Field label="Closes" value={closing} />
            <Field label="Workplace" value={job.workplace_type && <span className="capitalize">{job.workplace_type}</span>} />
            <Field label="City" value={job.city} />
            <Field label="State" value={job.state} />
            <Field label="Country" value={job.country} />
            <Field label="Experience" value={experience} />
            <Field label="Employment type" value={job.employment_type} />
            <Field label="Salary" value={job.salary_raw} />
            <Field label="Department" value={job.department} />
            <Field label="Team" value={job.team} />
            <Field label="Source" value={job.source_platform} />
          </dl>

          <section className="mt-5 rounded border bg-white p-4">
            <h2 className="text-sm font-semibold uppercase tracking-wide text-gray-500">Description</h2>
            {html ? (
              <div
                className="prose-job mt-3 text-sm leading-relaxed"
                // sanitized above with a strict allow-list
                dangerouslySetInnerHTML={{ __html: html }}
              />
            ) : job.description_text ? (
              <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed">{job.description_text}</p>
            ) : (
              <p className="mt-3 text-sm italic text-gray-400">The source didn’t include a description.</p>
            )}
          </section>
        </article>

        <aside className="space-y-4">
          <TrackingPanel key={`${job.id}:${job.notes ?? ''}`} job={job} />
          <section className="rounded border bg-white p-4 text-sm">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500">Stored files</h2>
            {job.files.length ? (
              <ul className="mt-2 space-y-1">
                {job.files.map((f) => (
                  <li key={f.name} className="flex justify-between gap-2">
                    <a
                      href={`/api/jobs/${job.id}/files/${f.name.split('/').map(encodeURIComponent).join('/')}`}
                      target="_blank"
                      rel="noreferrer"
                      className="truncate font-mono text-xs text-blue-700 hover:underline"
                    >
                      {f.name}
                    </a>
                    <span className="shrink-0 text-xs text-gray-400">{fmtSize(f.size)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-2 text-gray-400">No files.</p>
            )}
            {job.attachments?.some((a) => a.error) && (
              <ul className="mt-2 text-xs text-rose-700">
                {job.attachments.filter((a) => a.error).map((a, i) => (
                  <li key={i}>Attachment not downloaded: {a.error}</li>
                ))}
              </ul>
            )}
          </section>
          <section className="rounded border bg-white p-4 text-xs text-gray-600">
            <div>Job ID at source: <span className="font-mono">{job.job_id}</span></div>
            <div className="mt-1">First seen: {fmtDateTime(job.first_seen_at)}</div>
            <div>Last seen: {fmtDateTime(job.last_seen_at)}</div>
            {job.company_careers_url && (
              <a href={job.company_careers_url} target="_blank" rel="noreferrer noopener" className="mt-1 block text-blue-700 hover:underline">
                Company careers page ↗
              </a>
            )}
          </section>
        </aside>
      </div>
    </div>
  )
}

function TrackingPanel({ job }: { job: JobDetailT }) {
  const patch = useJobPatch()
  const [notes, setNotes] = useState(job.notes ?? '')  // remounted (key) when saved notes change
  const dirty = notes !== (job.notes ?? '')
  return (
    <section className="rounded border bg-white p-4 text-sm">
      <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500">Tracking</h2>
      <div className="mt-2 flex items-center justify-between">
        <span>Status</span>
        <StatusSelect
          value={job.track_status}
          disabled={patch.isPending}
          onChange={(s) => patch.mutate({ id: job.id, patch: { track_status: s } })}
        />
      </div>
      <label className="mt-3 flex items-center justify-between gap-2">
        <span>Applied on</span>
        <input
          type="date"
          className="rounded border px-2 py-1"
          value={job.applied_on ?? ''}
          onChange={(e) => patch.mutate({ id: job.id, patch: { applied_on: e.target.value || null } })}
        />
      </label>
      <label className="mt-3 block">
        <span>Notes</span>
        <textarea
          className="mt-1 h-32 w-full rounded border px-2 py-1"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="Referral, recruiter, interview prep…"
        />
      </label>
      <div className="mt-1 flex items-center gap-2">
        <button
          className="rounded bg-gray-900 px-3 py-1 text-white disabled:opacity-40"
          disabled={!dirty || patch.isPending}
          onClick={() => patch.mutate({ id: job.id, patch: { notes: notes.trim() ? notes : null } })}
        >
          Save notes
        </button>
        {patch.isError && <span className="text-xs text-rose-700">{String(patch.error)}</span>}
        {patch.isSuccess && !dirty && <span className="text-xs text-gray-500">Saved</span>}
      </div>
    </section>
  )
}
