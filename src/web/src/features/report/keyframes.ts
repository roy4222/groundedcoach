import { getBlob } from '@/lib/api/client'
import { currentSource, type Source } from '@/lib/api/source'
import type { Role } from '@/lib/coach/joints'
import type { Check } from '@/lib/coach/summary'
import type { Session } from './useAnalysisData'

/**
 * 「這一下的關鍵幀」的圖（沒有影片時顯示在舞台右下）。
 *
 * 真後端的取圖端點只認示範碼（PM 12/11：合約不加關鍵幀網址欄位；影片才用時效簽名網址），
 * `<img src>` 帶不了 Authorization 標頭，直接用網址會 401。上傳的 session 通常有影片、不會走到這裡，
 * /stream 出的 session 沒有影片，三張都是空的（PM 第 3 輪第 2 項）。所以：
 * - 來源有守門標頭（真後端＋示範碼）：帶標頭取圖（`getBlob`），轉成 object URL 給 `<img>`。
 *   同一張只取一次；`dispose()`（離開畫面）收掉做過的 object URL、停掉還在取的，之後再要就重取。
 * - 沒有標頭（範例資料、重播、後端開放）：直接用網址，和原本一樣（重播的關鍵幀是 base 底下的靜態檔）。
 * 端點本身不放寬：不帶示範碼照樣 401。
 */
export type KeyframeLoader = {
  /** 這張圖給 `<img src>` 用的網址；取不到丟 ApiError（dispose 之後回來的丟 AbortError）。 */
  load: (keyframeId: string) => Promise<string>
  dispose: () => void
}

/** 合約 C1 的取圖路徑（不含 base）。 */
export const keyframePath = (sessionId: string, keyframeId: string) =>
  `/api/sessions/${encodeURIComponent(sessionId)}/keyframes/${encodeURIComponent(keyframeId)}`

export function createKeyframeLoader(
  sessionId: string,
  deps: { source?: Source; fetchBlob?: typeof getBlob } = {},
): KeyframeLoader {
  const source = deps.source ?? currentSource()
  const fetchBlob = deps.fetchBlob ?? getBlob
  const direct = Object.keys(source.headers()).length === 0
  // 一輪＝這次 dispose 以前：取到的 object URL 記在這一輪，dispose 時一起收
  let round = { cache: new Map<string, Promise<string>>(), made: [] as string[], ctl: new AbortController() }

  return {
    load(keyframeId) {
      const path = keyframePath(sessionId, keyframeId)
      if (direct) return Promise.resolve(source.base() + path)
      const r = round
      const hit = r.cache.get(keyframeId)
      if (hit) return hit
      const p = fetchBlob(path, { signal: r.ctl.signal, source }).then((blob) => {
        if (r.ctl.signal.aborted) throw new DOMException('keyframe loader disposed', 'AbortError')
        const url = URL.createObjectURL(blob)
        r.made.push(url)
        return url
      })
      // 取不到的不留在快取：下次再要（例：換到別的下又換回來）會重取
      p.catch(() => r.cache.get(keyframeId) === p && r.cache.delete(keyframeId))
      r.cache.set(keyframeId, p)
      return p
    },
    dispose() {
      const r = round
      round = { cache: new Map(), made: [], ctl: new AbortController() }
      r.ctl.abort()
      for (const url of r.made) URL.revokeObjectURL(url)
    },
  }
}

type Keyframe = Session['keyframes'][number]

/** 這一點配哪一張關鍵幀：那一列檢查的關鍵幀裡挑規則指定的那一刻（joints.ts 的 role），沒有就拿那一下的其他張。 */
export function keyframeFor(keyframes: readonly Keyframe[], check: Pick<Check, 'rep' | 'keyframes'>, role: Role): Keyframe | null {
  const ids = new Set(check.keyframes)
  const mine = keyframes.filter((k) => (ids.size ? ids.has(k.id) : k.rep === check.rep))
  const pool = mine.length ? mine : keyframes.filter((k) => k.rep === check.rep)
  return pool.find((k) => k.role === role) ?? pool.find((k) => k.role === 'mid') ?? pool[0] ?? null
}
