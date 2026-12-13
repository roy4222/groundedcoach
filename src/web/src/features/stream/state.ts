/**
 * 伺服器串流頁的畫面狀態：把後端送來的 LiveEvent（C1f，`contracts/src/live.ts`）一則一則疊成畫面要的東西。
 * 純函式，不碰 WebSocket、不碰 DOM（vitest 直接拿合約的範例時間軸測）。連線本身在 `connection.ts`。
 */
import type { z } from 'zod'
import type { CloseReason, LiveEvent, LiveEventType } from '@contracts/live'

/**
 * 連線狀態（畫面上的字見 strings 的 st_*）。
 * idle：還沒按開始；connecting：建場次、開連線，還沒收到 hello；live：收到 hello、影格在跑；
 * stalled：後端說超過幾秒沒收到影格；disconnected：連線斷了、正在重連；closed：這一場結束（不能再接）。
 */
export type ConnStatus = 'idle' | 'connecting' | 'live' | 'stalled' | 'disconnected' | 'closed'

/** 17 點 COCO，每點 [y, x, score]（0–1，後端夾過）。 */
export type Kp = readonly (readonly [number, number, number])[]

type Ev<T extends LiveEventType> = Extract<LiveEvent, { type: T }>

/** 一組怎麼結束：set_end 的 reason（存了）或 set_discarded 的 reason（沒存）。 */
export type SetEnding = Ev<'set_end'>['reason'] | Ev<'set_discarded'>['reason']

export type SetResult = {
  set: number
  /** 這一組算到幾下；斷線時漏掉 set_end、只收到 report_ready 的組是 null。 */
  count: number | null
  /** 存成哪一場（看報告用）；沒存（set_discarded）是 null。 */
  sessionId: string | null
  ending: SetEnding | null
  /** 收到 report_ready 了。 */
  report: boolean
}

export type StreamState = {
  status: ConnStatus
  liveId: string | null
  /** 正在收的是第幾組、這一組到現在幾下（hello、rep_counted、set_end 更新）。 */
  set: number
  count: number
  /** 最新一則骨架；看不到人時後端不送，保留上一則（連線結束清掉）。 */
  kp: Kp | null
  /** 結束的組，舊的在前。 */
  sets: SetResult[]
  /** 這一組最新一則重大錯誤提示。 */
  cue: { rep: number; text: { en: string; zh: string } } | null
  /** 最新一則 error 事件的代碼（不斷線的錯誤）。 */
  error: Ev<'error'>['code'] | null
  /** closed 事件的原因。 */
  closed: z.infer<typeof CloseReason> | null
  stats: { received: number; dropped: number; fps: number } | null
  /** 每種事件收到幾則（給測試、真後端紀錄用，不顯示）。 */
  seen: Partial<Record<LiveEventType, number>>
}

export const INITIAL: StreamState = {
  status: 'idle',
  liveId: null,
  set: 1,
  count: 0,
  kp: null,
  sets: [],
  cue: null,
  error: null,
  closed: null,
  stats: null,
  seen: {},
}

/** 影格又進來了（骨架、計次、收幀數變多）：卡住就回到即時。後端沒有另外的「恢復」事件（C1f）。 */
const flowing = (s: StreamState): ConnStatus => (s.status === 'stalled' ? 'live' : s.status)

/** 疊一則事件。結束（closed）之後還收到的事件只記數，不改畫面。 */
export function reduce(s: StreamState, ev: LiveEvent): StreamState {
  const seen = { ...s.seen, [ev.type]: (s.seen[ev.type] ?? 0) + 1 }
  if (s.status === 'closed') return { ...s, seen }
  const next = { ...s, seen }
  switch (ev.type) {
    case 'hello':
      // 續接（resumed）的 hello 帶目前的組數、次數，畫面以它為準
      return { ...next, status: 'live', liveId: ev.live_id, set: ev.set, count: ev.count }
    case 'keypoints':
      return { ...next, status: flowing(s), kp: ev.kp }
    case 'rep_counted':
      return { ...next, status: flowing(s), set: ev.set, count: ev.count }
    case 'cue':
      return { ...next, cue: { rep: ev.rep, text: ev.text } }
    case 'set_end':
      return {
        ...next,
        set: ev.set + 1,
        count: 0,
        cue: null,
        sets: [...s.sets, { set: ev.set, count: ev.count, sessionId: ev.session_id, ending: ev.reason, report: false }],
      }
    case 'set_discarded':
      return {
        ...next,
        set: ev.set + 1,
        count: 0,
        cue: null,
        sets: [...s.sets, { set: ev.set, count: ev.count, sessionId: null, ending: ev.reason, report: false }],
      }
    case 'report_ready': {
      const i = s.sets.findIndex((x) => x.sessionId === ev.session_id)
      const sets = [...s.sets]
      // 斷線期間的 set_end 不補送：只有 report_ready 也要給得出報告連結
      if (i < 0) sets.push({ set: ev.set, count: null, sessionId: ev.session_id, ending: null, report: true })
      else sets[i] = { ...sets[i], report: true }
      return { ...next, sets }
    }
    case 'stalled':
      return { ...next, status: s.status === 'live' ? 'stalled' : s.status }
    case 'stats': {
      const more = s.stats !== null && ev.received > s.stats.received
      return { ...next, status: more ? flowing(s) : s.status, stats: { received: ev.received, dropped: ev.dropped, fps: ev.fps } }
    }
    case 'error':
      return { ...next, error: ev.code }
    case 'closed':
      return { ...next, status: 'closed', closed: ev.reason, kp: null }
    case 'pong':
      return next
  }
}
