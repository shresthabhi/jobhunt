import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, send, type JobPage, type SavedSearch } from '../lib/api'
import { describeFilters, filtersToParams } from '../lib/filters'
import { visitBaseline } from '../lib/lastVisit'
import { ErrorBox, Loading, fmtDateTime } from '../components/ui'

export default function SavedSearches() {
  const qc = useQueryClient()
  const { data, error, isLoading } = useQuery({
    queryKey: ['saved-searches'],
    queryFn: () => api<SavedSearch[]>('/saved-searches'),
  })
  const refresh = () => qc.invalidateQueries({ queryKey: ['saved-searches'] })
  const rename = useMutation({
    mutationFn: ({ id, name }: { id: number; name: string }) => send('PATCH', `/saved-searches/${id}`, { name }),
    onSuccess: refresh,
    onError: (e) => window.alert(e instanceof Error ? e.message : String(e)),
  })
  const remove = useMutation({
    mutationFn: (id: number) => send('DELETE', `/saved-searches/${id}`),
    onSuccess: refresh,
  })

  if (isLoading) return <Loading />
  if (error) return <ErrorBox error={error} />

  return (
    <div className="mx-auto max-w-4xl p-4">
      <h1 className="text-xl font-semibold">Saved searches</h1>
      {!data?.length ? (
        <p className="mt-4 rounded border border-dashed bg-white p-6 text-center text-sm text-gray-500">
          No saved searches. Set filters on the <Link to="/" className="text-blue-700 hover:underline">Jobs</Link> page
          and click <b>Save search</b>.
        </p>
      ) : (
        <ul className="mt-4 divide-y rounded border bg-white">
          {data.map((s) => (
            <li key={s.id} className="flex flex-wrap items-center gap-3 px-3 py-3">
              <div className="min-w-0 flex-1">
                <Link to={`/?${filtersToParams(s.filters)}`} className="font-medium text-blue-700 hover:underline">
                  {s.name}
                </Link>
                <p className="truncate text-xs text-gray-500">{describeFilters(s.filters)}</p>
                <p className="text-xs text-gray-400">saved {fmtDateTime(s.created_at)}</p>
              </div>
              <Counts filters={s.filters} />
              <button
                className="text-xs text-gray-600 hover:underline"
                onClick={() => {
                  const name = window.prompt('Rename search', s.name)
                  if (name?.trim() && name.trim() !== s.name) rename.mutate({ id: s.id, name: name.trim() })
                }}
              >
                Rename
              </button>
              <button
                className="text-xs text-rose-700 hover:underline"
                onClick={() => window.confirm(`Delete “${s.name}”?`) && remove.mutate(s.id)}
              >
                Delete
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** Live match count, and how many of those appeared since your last visit. */
function Counts({ filters }: { filters: SavedSearch['filters'] }) {
  const baseline = visitBaseline()
  const qs = filtersToParams(filters)
  qs.set('page_size', '1')
  const total = useQuery({ queryKey: ['jobs', 'count', qs.toString()], queryFn: () => api<JobPage>(`/jobs?${qs}`) })
  const newQs = new URLSearchParams(qs)
  if (baseline) newQs.set('seen_after', baseline)
  const fresh = useQuery({
    queryKey: ['jobs', 'count', newQs.toString()],
    queryFn: () => api<JobPage>(`/jobs?${newQs}`),
    enabled: baseline !== null,
  })
  return (
    <div className="text-right text-sm">
      <div className="tabular-nums">{total.data ? `${total.data.total.toLocaleString()} jobs` : '…'}</div>
      {baseline && (fresh.data?.total ?? 0) > 0 && (
        <Link to={`/?${newQs}`} className="text-xs text-blue-700 hover:underline">
          {fresh.data!.total.toLocaleString()} new since last visit
        </Link>
      )}
    </div>
  )
}
