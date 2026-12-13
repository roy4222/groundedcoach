import { useCallback, useEffect, useRef, useState } from 'react'
import type { z } from 'zod'
import type { Report as ReportSchema } from '@contracts/report'
import { api, uploadWithProgress } from '@/lib/api/client'
import { ApiError, ContractError } from '@/lib/api/errors'
import { pollJob, type Job } from '@/lib/api/useJob'
import { getSetting } from '@/lib/settings'
import { asUpload } from './recorder'

type Report = z.infer<typeof ReportSchema>

/** 面板顯示的「最新一組」交給 AI 教練的狀態。declined＝沒同意送雲端，這組只有即時提示。 */
export type CoachState =
  | { phase: 'idle' }
  | { phase: 'declined'; reps: number }
  | { phase: 'uploading'; reps: number; progress: number }
  | { phase: 'running'; reps: number; job: Job | null }
  | { phase: 'done'; reps: number; sessionId: string; report: Report | null; problem: 'broken' | 'missing' | null }
  | { phase: 'failed'; reps: number; message: string }

const transient = (e: unknown) => e instanceof ApiError && (e.code === 'unreachable' || (e.status ?? 0) >= 500)
const messageOf = (e: unknown) => (e instanceof Error ? e.message : String(e))

/**
 * 一組結束就送：既有的上傳函式（POST /api/jobs）→ 工作輪詢 → 讀報告（照合約驗；驗不過標「格式有誤」，不繞過驗證）。
 * 上一組還在分析時下一組又結束：兩組都照送，面板只跟最新一組（舊的那組好了從紀錄看）；所以舊的上傳不取消，只停舊的輪詢。
 */
export function useCoach(exercise: string) {
  const [state, setState] = useState<CoachState>({ phase: 'idle' })
  const seq = useRef(0)
  const stopPoll = useRef<() => void>(() => {})
  useEffect(() => () => stopPoll.current(), [])

  const submit = useCallback(
    async (clip: Promise<Blob> | null, reps: number) => {
      const my = ++seq.current
      stopPoll.current()
      const set = (s: CoachState) => {
        if (seq.current === my) setState(s)
      }
      if (!clip) return set({ phase: 'declined', reps })
      set({ phase: 'uploading', reps, progress: 0 })
      let jobId: string
      try {
        const fields = { exercise, user_id: getSetting('userId'), lang: getSetting('lang'), consent_cloud: true }
        jobId = (await uploadWithProgress(asUpload(await clip), fields, (progress) => set({ phase: 'uploading', reps, progress }))).job_id
      } catch (e) {
        return set({ phase: 'failed', reps, message: messageOf(e) })
      }
      if (seq.current !== my) return
      set({ phase: 'running', reps, job: null })
      stopPoll.current = pollJob(jobId, ({ job, error }) => {
        if (seq.current !== my) return
        if (job?.state === 'failed') return set({ phase: 'failed', reps, message: job.error?.message ?? 'failed' })
        if (error && !transient(error)) return set({ phase: 'failed', reps, message: messageOf(error) })
        if (job?.state !== 'done' || !job.session_id) return set({ phase: 'running', reps, job })
        const sessionId = job.session_id
        api.get<Report>('/api/sessions/{session_id}/report', { params: { session_id: sessionId } }).then(
          (report) => set({ phase: 'done', reps, sessionId, report, problem: null }),
          (e: unknown) => set({ phase: 'done', reps, sessionId, report: null, problem: e instanceof ContractError ? 'broken' : 'missing' }),
        )
      })
    },
    [exercise],
  )

  return { state, submit }
}
