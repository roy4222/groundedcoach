import { useEffect, useState } from 'react'
import { api } from '@/lib/api/client'
import { useGet } from '@/lib/api/useGet'
import { type Data, POLL_MS, hasNewRows, idleExpired, isLiveSet, isOther } from './stats'

const PATH = '/api/jobs/{job_id}/mcp/calls'

/** 自動更新：off＝不自動更新（一般工作、還沒讀到）；on；paused＝按了暫停；idle＝連續 30 秒沒有新列，停了。 */
export type Refresh = 'off' | 'on' | 'paused' | 'idle'

/**
 * Agent 流程紀錄的資料。一般工作讀一次（同 useGet，行為不變）。即時那組（web-<set_key>，ROY-781）還在做：
 * 畫面出來後每 2 秒重讀，有新列才換畫面（不回到載入中）；分頁藏起來時不讀，回來馬上讀一次；離開這頁就停；
 * 連續 30 秒沒有新列就停（idle），按「繼續」再開。重讀失敗不蓋掉畫面，下一次再試。
 * 不屬於任何工作的呼叫（other，ROY-789）：讀一次、不自動更新（存完背景點連結進來就是最新的；要看新的重新整理）。
 */
export function useAgentLog(jobId: string) {
  const live = isLiveSet(jobId)
  const first = useGet<Data>(PATH, { job_id: jobId })
  // 重讀到的資料、暫停／停止都綁著是哪一次初讀（first.data）：換了 id 或按「再試一次」就自動作廢，不用另外清。
  const [fresh, setFresh] = useState<{ base: Data; data: Data } | null>(null)
  const [stop, setStop] = useState<{ base: Data; why: 'paused' | 'idle' } | null>(null)
  const base = first.data
  const data = base && fresh?.base === base ? fresh.data : base
  const refresh: Refresh = !live || !base ? 'off' : stop?.base === base ? stop.why : 'on'

  // 每次畫面換成新資料（data 變了）這段就重來一次：計時從頭算 2 秒、30 秒，跟「有新列」重新起算是同一件事。
  useEffect(() => {
    if (refresh !== 'on' || !base || !data) return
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
        if (hasNewRows(data!, next)) {
          lastChangeAt = Date.now()
          setFresh({ base: base!, data: next })
        }
      } catch {
        if (!alive || c.signal.aborted) return // 藏起來時取消的：回來再讀；其他錯（斷線、逾時）下一次再試
      }
      if (idleExpired(lastChangeAt, Date.now())) setStop({ base: base!, why: 'idle' })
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
  }, [refresh, base, data, jobId])

  return {
    ...first,
    data,
    live,
    other: isOther(jobId),
    refresh,
    pause: () => base && setStop({ base, why: 'paused' }),
    resume: () => setStop(null),
  }
}
