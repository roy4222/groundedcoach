import { on } from '@/lib/events'

/**
 * 影片只留在瀏覽器記憶體（不寫進 localStorage／IndexedDB，重新整理就沒了）：
 * - 上傳頁、頁面內錄影（D8a6）把要分析的影片放進來：`setPendingClip`。
 * - 上傳頁開頁時看有沒有待上傳的影片（錄完交棒、失敗重試）：`getPendingClip`。
 * - 分析工作完成（`job_done`、state＝done）時，待上傳的影片對到 session；分析畫面（D8a8）用
 *   `getClipForSession(sessionId)` 拿來回放。
 */
export type PendingClip = {
  blob: Blob
  /** 檔名（錄影的沒有檔名就給一個） */
  name: string
  /** 哪個動作（例：bicep_curl）；不知道是 null */
  exercise: string | null
  /** 上傳後的工作代號；還沒上傳是 null */
  jobId: string | null
}

/** 最多記幾支已對到 session 的影片（每支可能幾十 MB，舊的先丟）。 */
export const MAX_SESSION_CLIPS = 3

let pending: PendingClip | null = null
const bySession = new Map<string, Blob>()

export function setPendingClip(
  blob: Blob,
  meta: { name?: string; exercise?: string | null; jobId?: string | null } = {},
): PendingClip {
  pending = {
    blob,
    name: meta.name ?? (blob instanceof File ? blob.name : 'clip'),
    exercise: meta.exercise ?? null,
    jobId: meta.jobId ?? null,
  }
  return pending
}

export function getPendingClip(): PendingClip | null {
  return pending
}

export function clearPendingClip(): void {
  pending = null
}

export function getClipForSession(sessionId: string): Blob | null {
  return bySession.get(sessionId) ?? null
}

/**
 * 工作結束：done 且有 session 就把待上傳的影片對過去（待上傳影片記了別的 jobId 就不動）。
 * failed 時留著待上傳的影片，給「重試」用。
 */
export function attachToSession(event: { jobId: string; state: 'done' | 'failed'; sessionId: string | null }): void {
  if (event.state !== 'done' || event.sessionId === null || pending === null) return
  if (pending.jobId !== null && pending.jobId !== event.jobId) return
  bySession.delete(event.sessionId)
  bySession.set(event.sessionId, pending.blob)
  while (bySession.size > MAX_SESSION_CLIPS) bySession.delete(bySession.keys().next().value!)
  pending = null
}

on('job_done', attachToSession)

/** 測試用：清空全部。 */
export function resetClipStore(): void {
  pending = null
  bySession.clear()
}
