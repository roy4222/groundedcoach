import { useEffect, useState } from 'react'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import type { Report as ReportSchema } from '@contracts/report'
import type { Series as SeriesSchema } from '@contracts/series'
import { Session as SessionSchema } from '@contracts/session'
import { api, TIMEOUT_MS } from '@/lib/api/client'
import { ApiError, ContractError } from '@/lib/api/errors'
import { currentSource } from '@/lib/api/source'
import { isKnownUnit } from './format'

export type Session = z.infer<typeof SessionSchema>
export type Series = z.infer<typeof SeriesSchema>
export type Report = z.infer<typeof ReportSchema>
type CatalogData = z.infer<typeof Catalog>
export type ExerciseName = CatalogData['exercises'][number]['name']

/** 資料上的問題，畫面照常顯示其他部分，並把這些列出來（不默默吞掉）。 */
export type DataWarning = { kind: 'unit'; key: string; label: string; unit: string } | { kind: 'series'; message: string }

/**
 * 報告的狀態：ready＝有、照合約驗過；missing＝還沒好（404）；invalid＝後端回了但格式不合合約（不繞過驗證，畫面寫「報告格式有誤」）；
 * error＝其他讀不到（連不上、5xx）。
 */
export type ReportState = 'ready' | 'missing' | 'invalid' | 'error'

/** 報告讀不到或格式有誤時給開發者的資訊（「複製錯誤資訊」用；畫面上不直接顯示代號）。 */
export type ReportProblem = { message: string; jobId: string | null }

export type AnalysisData = {
  session: Session
  series: Series | null
  report: Report | null
  reportState: ReportState
  reportProblem: ReportProblem | null
  exerciseName: ExerciseName | null
  warnings: DataWarning[]
}

export type AnalysisState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; data: AnalysisData }

const SESSION = '/api/sessions/{session_id}'

/**
 * 單位守門：合約沒有的單位（例：公分）整個 session 會被 client 擋下。這裡把那幾個指標拿掉、記一條警告，
 * 剩下的再照合約驗一次；驗得過就照常顯示其他數字，驗不過就照原本的錯誤處理。壞資料不會進畫面。
 */
export function dropUnknownUnits(raw: unknown): { session: unknown; warnings: DataWarning[] } {
  if (!raw || typeof raw !== 'object' || !Array.isArray((raw as { metrics_meta?: unknown }).metrics_meta))
    return { session: raw, warnings: [] }
  const s = structuredClone(raw) as {
    metrics_meta: { key: string; label?: string; unit: string }[]
    reps?: { metrics?: Record<string, unknown> }[]
    set_metrics?: Record<string, unknown>
  }
  const bad = s.metrics_meta.filter((m) => !isKnownUnit(m.unit))
  const warnings: DataWarning[] = bad.map((m) => ({ kind: 'unit', key: m.key, label: m.label ?? m.key, unit: String(m.unit) }))
  const badKeys = new Set(bad.map((m) => m.key))
  s.metrics_meta = s.metrics_meta.filter((m) => !badKeys.has(m.key))
  for (const key of badKeys) {
    for (const r of s.reps ?? []) if (r.metrics) delete r.metrics[key]
    if (s.set_metrics) delete s.set_metrics[key]
  }
  return { session: s, warnings }
}

async function loadSession(sessionId: string): Promise<{ session: Session; warnings: DataWarning[] }> {
  try {
    return { session: await api.get<Session>(SESSION, { params: { session_id: sessionId } }), warnings: [] }
  } catch (err) {
    if (!(err instanceof ContractError)) throw err
    const source = currentSource()
    const res = await (source.fetch ?? fetch)(`${source.base()}/api/sessions/${encodeURIComponent(sessionId)}`, {
      headers: { Accept: 'application/json', ...source.headers() },
      signal: AbortSignal.timeout(TIMEOUT_MS),
    })
    if (!res.ok) throw err
    const { session, warnings } = dropUnknownUnits(await res.json())
    const parsed = SessionSchema.safeParse(session)
    if (!warnings.length || !parsed.success) throw err
    return { session: parsed.data, warnings }
  }
}

const message = (err: unknown) => (err instanceof Error ? err.message : String(err))

/**
 * 報告不合合約時，只為了「複製錯誤資訊」再讀一次原始回應、取出工作代號（trace.job_id）。
 * 報告內容一律不拿來顯示（Spec：報告格式有誤時不繞過驗證）；讀不到就是 null。
 */
async function peekJobId(sessionId: string): Promise<string | null> {
  try {
    const source = currentSource()
    const res = await (source.fetch ?? fetch)(`${source.base()}/api/sessions/${encodeURIComponent(sessionId)}/report`, {
      headers: { Accept: 'application/json', ...source.headers() },
      signal: AbortSignal.timeout(TIMEOUT_MS),
    })
    const id = ((await res.json()) as { trace?: { job_id?: unknown } } | null)?.trace?.job_id
    return typeof id === 'string' && /^[\w.:-]{1,128}$/.test(id) ? id : null
  } catch {
    return null
  }
}

/** 並行讀 session、序列、報告（＋動作目錄的名稱）。報告還沒好時其他照樣顯示。換 session 時呼叫端用 key 重掛。 */
export function useAnalysisData(sessionId: string): AnalysisState {
  const [state, setState] = useState<AnalysisState>({ status: 'loading' })
  useEffect(() => {
    let alive = true
    const params = { session_id: sessionId }
    void Promise.allSettled([
      loadSession(sessionId),
      api.get<Series>('/api/sessions/{session_id}/series', { params }),
      api.get<Report>('/api/sessions/{session_id}/report', { params }),
      api.get<CatalogData>('/api/exercises'),
    ]).then(async ([session, series, report, catalog]) => {
      if (!alive) return
      if (session.status === 'rejected') return setState({ status: 'error', message: message(session.reason) })
      const { session: s, warnings } = session.value
      if (series.status === 'rejected') warnings.push({ kind: 'series', message: message(series.reason) })
      const reportState: ReportState =
        report.status === 'fulfilled'
          ? 'ready'
          : report.reason instanceof ApiError && report.reason.status === 404
            ? 'missing'
            : report.reason instanceof ContractError
              ? 'invalid'
              : 'error'
      const reportProblem: ReportProblem | null =
        report.status === 'rejected' && reportState !== 'missing'
          ? { message: message(report.reason), jobId: reportState === 'invalid' ? await peekJobId(sessionId) : null }
          : null
      if (!alive) return
      const exercise = catalog.status === 'fulfilled' ? catalog.value.exercises.find((e) => e.id === s.exercise) : undefined
      setState({
        status: 'ready',
        data: {
          session: s,
          series: series.status === 'fulfilled' ? series.value : null,
          report: report.status === 'fulfilled' ? report.value : null,
          reportState,
          reportProblem,
          exerciseName: exercise?.name ?? null,
          warnings,
        },
      })
    })
    return () => {
      alive = false
    }
  }, [sessionId])
  return state
}
