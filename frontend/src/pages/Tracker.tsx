import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, type Job, type JobPage, type TrackStatus } from '../lib/api'
import { useJobPatch } from '../lib/hooks'
import { ErrorBox, Loading, STATUS_STYLE, StatusSelect, fmtDate } from '../components/ui'

const COLUMNS: { status: TrackStatus; title: string }[] = [
  { status: 'saved', title: 'Saved' },
  { status: 'applied', title: 'Applied' },
  { status: 'interviewing', title: 'Interviewing' },
  { status: 'offer', title: 'Offer' },
  { status: 'rejected', title: 'Rejected' },
]

/** Every tracked job (any status but "new"), closed postings included. */
async function fetchTracked(): Promise<Job[]> {
  const out: Job[] = []
  const qs = new URLSearchParams({ include_closed: 'true', page_size: '200', sort: 'first_seen' })
  COLUMNS.forEach((c) => qs.append('status', c.status))
  for (let page = 1; ; page++) {
    qs.set('page', String(page))
    const r = await api<JobPage>(`/jobs?${qs}`)
    out.push(...r.items)
    if (out.length >= r.total || r.items.length === 0) return out
  }
}

export default function Tracker() {
  const { data, error, isLoading } = useQuery({ queryKey: ['tracker'], queryFn: fetchTracked })
  const patch = useJobPatch()
  const [over, setOver] = useState<TrackStatus | null>(null)

  if (isLoading) return <Loading />
  if (error) return <ErrorBox error={error} />
  const jobs = data ?? []

  const move = (id: number, status: TrackStatus) => {
    const job = jobs.find((j) => j.id === id)
    if (job && job.track_status !== status) patch.mutate({ id, patch: { track_status: status } })
  }

  return (
    <div className="p-4">
      <div className="flex flex-wrap items-baseline gap-3">
        <h1 className="text-xl font-semibold">Tracker</h1>
        <span className="text-sm text-gray-600">
          {jobs.length} tracked jobs · drag cards between columns, or use the status menu
        </span>
        {patch.isError && <span className="text-sm text-rose-700">{String(patch.error)}</span>}
      </div>
      {jobs.length === 0 && (
        <p className="mt-4 rounded border border-dashed bg-white p-6 text-center text-sm text-gray-500">
          Nothing tracked yet. Set a job’s status to <b>saved</b> or <b>applied</b> on the{' '}
          <Link to="/" className="text-blue-700 hover:underline">Jobs</Link> page and it shows up here.
        </p>
      )}
      <div className="mt-4 grid auto-cols-[minmax(16rem,1fr)] grid-flow-col gap-3 overflow-x-auto pb-4">
        {COLUMNS.map((col) => {
          const items = jobs.filter((j) => j.track_status === col.status)
          return (
            <section
              key={col.status}
              aria-label={col.title}
              onDragOver={(e) => {
                e.preventDefault()
                setOver(col.status)
              }}
              onDragLeave={() => setOver((o) => (o === col.status ? null : o))}
              onDrop={(e) => {
                e.preventDefault()
                setOver(null)
                const id = Number(e.dataTransfer.getData('text/plain'))
                if (id) move(id, col.status)
              }}
              className={`flex min-h-[60vh] flex-col rounded border bg-gray-100 p-2 ${over === col.status ? 'ring-2 ring-blue-400' : ''}`}
            >
              <h2 className="mb-2 flex items-center justify-between px-1 text-sm font-semibold">
                <span className={`rounded px-1.5 ${STATUS_STYLE[col.status]}`}>{col.title}</span>
                <span className="text-xs text-gray-500">{items.length}</span>
              </h2>
              <div className="space-y-2">
                {items.map((j) => (
                  <Card key={j.id} job={j} onMove={move} />
                ))}
              </div>
            </section>
          )
        })}
      </div>
    </div>
  )
}

function Card({ job: j, onMove }: { job: Job; onMove: (id: number, s: TrackStatus) => void }) {
  const patch = useJobPatch()
  return (
    <article
      draggable
      onDragStart={(e) => {
        e.dataTransfer.setData('text/plain', String(j.id))
        e.dataTransfer.effectAllowed = 'move'
      }}
      className="cursor-grab rounded border bg-white p-2 text-sm shadow-sm active:cursor-grabbing"
    >
      <Link to={`/jobs/${j.id}`} className="font-medium hover:text-blue-700 hover:underline">
        {j.role_title ?? 'untitled'}
      </Link>
      <div className="text-xs text-gray-600">
        {j.company_name}
        {j.city ? ` · ${j.city}` : ''}
      </div>
      {!j.is_active && <div className="mt-1 text-xs text-rose-700">Posting closed</div>}
      {j.notes && <p className="mt-1 line-clamp-2 text-xs text-gray-500">{j.notes}</p>}
      <div className="mt-2">
        <StatusSelect value={j.track_status} onChange={(s) => onMove(j.id, s)} />
      </div>
      {j.track_status !== 'saved' && (
        <label className="mt-2 flex items-center justify-between gap-2 text-xs text-gray-500">
          <span>{j.applied_on ? `Applied ${fmtDate(j.applied_on)}` : <i className="text-gray-400">applied date not set</i>}</span>
          <input
            type="date"
            aria-label="Applied on"
            className="min-w-0 max-w-[8.5rem] rounded border px-1 py-0.5 text-xs"
            value={j.applied_on ?? ''}
            onChange={(e) => patch.mutate({ id: j.id, patch: { applied_on: e.target.value || null } })}
          />
        </label>
      )}
    </article>
  )
}
