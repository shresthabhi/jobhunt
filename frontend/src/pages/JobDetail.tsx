import { useMemo } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import DOMPurify from 'dompurify'
import { api, type JobDetail as JobDetailT, type JobEvent } from '../lib/api'
import { ErrorBox, Field, Loading, RemoteBadge, UpdatedBadge, fmtDate, fmtDateTime } from '../components/ui'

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

const EVENT_LABEL: Record<JobEvent['kind'], string> = {
  opened: 'First seen',
  edited: 'Updated by the employer',
  closed: 'Closed',
  reopened: 'Reopened',
}
const CHANGE_LABEL: Record<string, string> = {
  role_title: 'title',
  location_raw: 'location',
  experience_raw: 'experience',
  salary_raw: 'salary',
  description_text: 'description',
  posted_date: 'posting date',
  source_updated_date: 'date on the site',
}

function History({ jobId }: { jobId: number }) {
  const { data: events } = useQuery({
    queryKey: ['job-history', jobId],
    queryFn: () => api<JobEvent[]>(`/jobs/${jobId}/history`),
  })
  if (!events?.length) return null
  return (
    <section className="rounded border bg-white p-4 text-xs text-gray-600">
      <h2 className="font-semibold uppercase tracking-wide text-gray-500">History</h2>
      <ol className="mt-2 space-y-1.5">
        {events.map((e, i) => (
          <li key={i}>
            <span className="font-medium text-gray-800">{EVENT_LABEL[e.kind]}</span> · {fmtDateTime(e.created_at)}
            {e.changes && (
              <div className="text-gray-500">
                Changed: {Object.keys(e.changes).map((k) => CHANGE_LABEL[k] ?? k.replaceAll('_', ' ')).join(', ')}
              </div>
            )}
          </li>
        ))}
      </ol>
    </section>
  )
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
            {!job.is_active && <span className="ml-2 rounded bg-rose-100 px-1.5 text-xs text-rose-800">closed</span>}{' '}
            <UpdatedBadge job={job} />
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
            <Field
              label="Workplace"
              value={
                job.workplace_type === 'remote' ? (
                  <RemoteBadge workplace={job.workplace_type} />
                ) : (
                  job.workplace_type && <span className="capitalize">{job.workplace_type}</span>
                )
              }
            />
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
          <History jobId={job.id} />
        </aside>
      </div>
    </div>
  )
}
