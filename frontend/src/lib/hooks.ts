import { useMutation, useQueryClient } from '@tanstack/react-query'
import { send, type JobDetail, type TrackStatus } from './api'

export type JobPatch = { track_status?: TrackStatus; notes?: string | null; applied_on?: string | null }

/** PATCH /jobs/{id}; refreshes every list/detail that might show the job. */
export function useJobPatch() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, patch }: { id: number; patch: JobPatch }) =>
      send<JobDetail>('PATCH', `/jobs/${id}`, patch),
    onSuccess: (job) => {
      qc.setQueryData(['job', job.id], job)
      qc.invalidateQueries({ queryKey: ['jobs'] })
      qc.invalidateQueries({ queryKey: ['tracker'] })
      qc.invalidateQueries({ queryKey: ['facets'] })
    },
  })
}
