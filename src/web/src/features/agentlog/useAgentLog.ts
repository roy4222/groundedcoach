import { useEffect, useState } from 'react'
import { api } from '@/lib/api/client'
import { ApiError } from '@/lib/api/errors'
import { useGet } from '@/lib/api/useGet'
import { type Data, POLL_MS, hasNewRows, idleExpired, isLiveSet, isOther } from './stats'

const PATH = '/api/jobs/{job_id}/mcp/calls'

/** 自動更新：off＝不自動更新（一般工作、還沒讀到）；on；paused＝按了暫停；idle＝連續 30 秒沒有新列，停了。 */
export type Refresh = 'off' | 'on' | 'paused' | 'idle'

const notFound = (e: unknown) => e instanceof ApiError && e.status === 404

/**
 * Agent 流程紀錄的資料。一般工作讀一次（同 useGet，行為不變）。即時那組（web-<set_key>，ROY-781）還在做：
 * 畫面出來後每 2 秒重讀，有新列才換畫面（不回到載入中）；分頁藏起來時不讀，回來馬上讀一次；離開這頁就停；
 * 連續 30 秒沒有新列就停（idle），按「繼續」再開。重讀失敗不蓋掉畫面，下一次再試。
 * 即時那組剛開時（ROY-792）：這組一下都還沒問完，第一次讀到 404，一樣每 2 秒重讀（畫面寫「還沒有呼叫」），
 * 讀到了就換成那組的畫面；30 秒都還是 404 就停，按「再試一次」或「繼續」再讀。一般工作、other 的 404 照舊不重讀。
 * 不屬於任何工作的呼叫（other，ROY-789）：讀一次、不自動更新（存完背景點連結進來就是最新的；要看新的重新整理）。
 */
export function useAgentLog(jobId: string) {
  const live = isLiveSet(jobId)
  const first = useGet<Data>(PATH, { job_id: jobId })
  // 重讀到的資料、暫停／停止都綁著是哪一次初讀（first 的結果：資料，或即時那組的 404 錯誤）：
  // 換了 id 或按「再試一次」就自動作廢，不用另外清。
  const waiting = live && first.data === null && notFound(first.error) // 即時那組還沒有列（404），等它出現
  const anchor: object | null = first.data ?? (waiting ? first.error : null)
  const [fresh, setFresh] = useState<{ anchor: object; data: Data } | null>(null)
  const [stop, setStop] = useState<{ anchor: object; why: 'paused' | 'idle' } | null>(null)
  const data = anchor && fresh?.anchor === anchor ? fresh.data : first.data
  const refresh: Refresh = !live || !anchor ? 'off' : stop?.anchor === anchor ? stop.why : 'on'

  // 每次畫面換成新資料（data 變了）這段就重來一次：計時從頭算 2 秒、30 秒，跟「有新列」重新起算是同一件事。
  useEffect(() => {
    if (refresh !== 'on' || !anchor) return
    let lastChangeAt = Date.now()
    let timer: ReturnType<typeof setTimeout> | undefined
    let ctl: AbortController | undefined
    let alive = true
    const schedule = (ms: number) => {
      clearTimeout(timer)
      timer = setTimeout(tick, ms)
    }
    async function tick() {
      if (document.hidden) return // 藏起來時不讀；回到分頁由 visibilitychange 接著讀
      const c = (ctl = new AbortController())
      try {
        const next = await api.get<Data>(PATH, { params: { job_id: jobId }, signal: c.signal })
        if (!alive) return
        // 還沒有畫面（一直是 404）時，讀到就是新東西
        if (!data || hasNewRows(data, next)) {
          lastChangeAt = Date.now()
          setFresh({ anchor: anchor!, data: next })
        }
      } catch {
        // 藏起來時取消的：回來再讀；其他錯（還是 404、斷線、逾時）下一次再試
        if (!alive || c.signal.aborted) return
      }
      if (idleExpired(lastChangeAt, Date.now())) setStop({ anchor: anchor!, why: 'idle' })
      else schedule(POLL_MS)
    }
    const onVisibility = () => {
      if (document.hidden) {
        clearTimeout(timer)
        ctl?.abort()
      } else {
        lastChangeAt = Date.now() // 回到分頁重新算 30 秒
        schedule(0)
      }
    }
    document.addEventListener('visibilitychange', onVisibility)
    schedule(POLL_MS)
    return () => {
      alive = false
      clearTimeout(timer)
      ctl?.abort()
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [refresh, anchor, data, jobId])

  return {
    ...first,
    data,
    // 404 之後重讀到了：不再當錯誤（頁面換成那組的畫面）
    error: data ? null : first.error,
    live,
    other: isOther(jobId),
    refresh,
    pause: () => anchor && setStop({ anchor, why: 'paused' }),
    resume: () => setStop(null),
  }
}
