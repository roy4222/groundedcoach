import { useEffect, useState } from 'react'
import type { z } from 'zod'
import type { JobStatus } from '@contracts/job'
import { emit } from '@/lib/events'
import { api } from './client'
import { ApiError } from './errors'

export type Job = z.output<typeof JobStatus>
export type JobUpdate = { job: Job | null; error: Error | null }

export const POLL_MS = 1000

function isTransient(error: unknown): boolean {
  return error instanceof ApiError && (error.code === 'unreachable' || (error.status ?? 0) >= 500)
}

/**
 * 每 intervalMs 問一次工作狀態，done 或 failed 就停並發 `job_done`。
 * 暫時性的錯誤（連不上、5xx：例如後端重啟時入口回 502）回報錯誤但繼續輪詢；
 * 其他錯誤（格式不合、4xx）停下，重試也不會好。
 * 回傳停止函式。
 */
export function pollJob(jobId: string, onUpdate: (u: JobUpdate) => void, intervalMs = POLL_MS): () => void {
  const ctl = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  let last: Job | null = null

  const tick = async () => {
    try {
      const job = await api.get<Job>('/api/jobs/{job_id}', { params: { job_id: jobId }, signal: ctl.signal })
      if (ctl.signal.aborted) return
      last = job
      onUpdate({ job, error: null })
      if (job.state === 'done' || job.state === 'failed') {
        emit('job_done', { jobId, state: job.state, sessionId: job.session_id })
        return
      }
    } catch (error) {
      if (ctl.signal.aborted) return
      onUpdate({ job: last, error: error as Error })
      if (!isTransient(error)) return
    }
    timer = setTimeout(tick, intervalMs)
  }

  void tick()
  return () => {
    ctl.abort()
    clearTimeout(timer)
  }
}

/** 畫面用：`const { job, error } = useJob(jobId)`。jobId 是 null 就不輪詢。 */
export function useJob(jobId: string | null, intervalMs = POLL_MS): JobUpdate {
  const [state, setState] = useState<JobUpdate & { jobId: string | null }>({ jobId, job: null, error: null })
  useEffect(() => {
    if (!jobId) return
    return pollJob(jobId, (u) => setState({ jobId, ...u }), intervalMs)
  }, [jobId, intervalMs])
  // jobId 換了、新的結果還沒回來前，不顯示上一個工作的資料
  return state.jobId === jobId ? { job: state.job, error: state.error } : { job: null, error: null }
}
