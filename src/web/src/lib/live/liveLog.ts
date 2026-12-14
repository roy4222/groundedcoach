/**
 * 導覽列的「AI 流程紀錄」入口要知道即時頁現在做的這組（ROY-796）：一個小的全域狀態，不碰 React。
 * - current：即時頁開著、而且這組拿過 200（後端寫了這組的紀錄，`/agent-log/web-<set_key>` 看得到）時是這組；
 *   這組還沒拿到 200、換到下一組、離開即時頁都是 null（導覽列這時進入口頁 `/agent-log`）。
 * - last：最近一組拿過 200 的即時，記在這個瀏覽器（localStorage），入口頁列「最近一組即時」用；重新整理、隔天都還在。
 *   set_key 是隨機的 UUID，不含個人資料。
 * - livePageOpen：即時頁開著，導覽列的入口用新分頁開（setLivePageOpen）。
 */
export type LiveLogSet = { key: string; exercise: string; at: number }

const LAST_KEY = 'gc.live.lastLogSet'
const SET_KEY = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

let current: LiveLogSet | null = null
const listeners = new Set<() => void>()

/** 即時頁呼叫：這組拿過 200 就給這組（set_key、動作），沒有就給 null。同一組重複給不通知。 */
export function setCurrentLiveLog(set: { key: string; exercise: string } | null, now = Date.now()) {
  if ((current?.key ?? null) === (set?.key ?? null)) return
  current = set ? { key: set.key, exercise: set.exercise, at: now } : null
  if (current) {
    try {
      localStorage.setItem(LAST_KEY, JSON.stringify(current))
    } catch {
      // 存不進去：入口頁就只看不到「最近一組即時」
    }
  }
  for (const fn of [...listeners]) fn()
}

export const getCurrentLiveLog = (): LiveLogSet | null => current

let livePageOpen = false

/**
 * 即時頁開著（ROY-796 審查 P2-3）：導覽列的 AI 流程紀錄這時用新分頁開，原分頁留在即時頁，
 * 這組做到一半的不會因為切頁、即時頁卸載而丟掉。即時頁掛上時給 true、離開時給 false。
 */
export function setLivePageOpen(open: boolean) {
  if (livePageOpen === open) return
  livePageOpen = open
  for (const fn of [...listeners]) fn()
}

export const isLivePageOpen = (): boolean => livePageOpen

export function subscribeLiveLog(fn: () => void): () => void {
  listeners.add(fn)
  return () => void listeners.delete(fn)
}

/** 最近一組拿過 200 的即時；沒有、格式不對都回 null。 */
export function lastLiveLog(): LiveLogSet | null {
  try {
    const v = JSON.parse(localStorage.getItem(LAST_KEY) ?? 'null') as Partial<LiveLogSet> | null
    if (!v || typeof v.key !== 'string' || !SET_KEY.test(v.key) || typeof v.exercise !== 'string' || typeof v.at !== 'number') return null
    return { key: v.key, exercise: v.exercise, at: v.at }
  } catch {
    return null
  }
}

/** 這組的 AI 流程紀錄的 job_id（後端稽核用 `web-<set_key>`）。 */
export const liveLogJobId = (set: Pick<LiveLogSet, 'key'>) => `web-${set.key}`
