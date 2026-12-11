import { ErrorResponse } from '@contracts/common'
import { LiveSession } from '@contracts/live'
import { ensureUserId } from '@/app/user'
import { TIMEOUT_MS } from '@/lib/api/client'
import { currentSource } from '@/lib/api/source'

/**
 * 即時場次的 HTTP（C1f 的 `liveEndpoints`）。即時端點不在 `lib/api` 的合約端點表裡（要靠 live_id 串起來），
 * 所以不走 `api.post`；網址前綴、守門標頭一樣用目前的資料來源。
 */

/** 建立場次：`POST /api/live/sessions`（帶示範碼），回 live_id。同時只有一場：後端會關掉舊的那場。 */
export async function openLiveSession(exercise: string, fetchImpl: typeof fetch = fetch): Promise<string> {
  const source = currentSource()
  const res = await fetchImpl(`${source.base()}/api/live/sessions`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', ...source.headers() },
    body: JSON.stringify({ exercise, user_id: ensureUserId() }),
    signal: AbortSignal.timeout(TIMEOUT_MS),
  })
  const body: unknown = await res.json().catch(() => undefined)
  if (res.status !== 201) {
    const err = ErrorResponse.safeParse(body)
    throw new Error(`POST /api/live/sessions → ${res.status} ${err.success ? err.data.error.code : ''}`.trim())
  }
  return LiveSession.parse(body).live_id
}

/**
 * 結束場次：`DELETE /api/live/sessions/{live_id}`（只認 live_id，不帶示範碼）。這一組有算到，後端照 set_end 收尾。
 * 不等回應；keepalive：關分頁時也送得出去。
 */
export function closeLiveSession(liveId: string, fetchImpl: typeof fetch = fetch): void {
  const url = `${currentSource().base()}/api/live/sessions/${encodeURIComponent(liveId)}`
  fetchImpl(url, { method: 'DELETE', keepalive: true }).catch(() => {})
}
