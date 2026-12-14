/**
 * 畫面之間的事件：畫面不互相 import，要通知別的畫面就 emit，要聽就 on。
 * 新事件在 AppEvents 加一個鍵（名稱→內容的型別）。
 */
export type AppEvents = {
  /** 一組做完（即時模式數完一組時發；休息計時之類的聽這個） */
  set_end: { exercise: string; reps: number }
  /** 分析工作結束（useJob 輪詢到 done 或 failed 時發） */
  job_done: { jobId: string; state: 'done' | 'failed'; sessionId: string | null }
  /** 即時頁按了暫停（paused: true）、繼續或離開（false）：組間休息倒數跟著停、接著倒（ROY-796） */
  live_pause: { paused: boolean }
}

type Handler<K extends keyof AppEvents> = (payload: AppEvents[K]) => void

const handlers = new Map<keyof AppEvents, Set<Handler<never>>>()

/** 訂閱事件，回傳取消訂閱的函式（可直接當 useEffect 的清理函式）。 */
export function on<K extends keyof AppEvents>(name: K, handler: Handler<K>): () => void {
  let set = handlers.get(name)
  if (!set) handlers.set(name, (set = new Set()))
  set.add(handler as Handler<never>)
  return () => {
    set.delete(handler as Handler<never>)
  }
}

/** 發事件。某個訂閱者丟錯不影響其他訂閱者（錯誤印到 console）。 */
export function emit<K extends keyof AppEvents>(name: K, payload: AppEvents[K]): void {
  for (const handler of [...(handlers.get(name) ?? [])]) {
    try {
      (handler as Handler<K>)(payload)
    } catch (error) {
      console.error(`[events] ${name} 的訂閱者丟錯`, error)
    }
  }
}
