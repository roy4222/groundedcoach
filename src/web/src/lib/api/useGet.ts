import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'
import { getSetting, subscribe } from '@/lib/settings'
import { api } from './client'

export type GetState<T> = { data: T | null; error: Error | null; loading: boolean; reload: () => void }

/**
 * 畫面用的 GET：`const { data, error, loading } = useGet<Catalog>('/api/exercises')`。
 * 路徑用合約的樣板；回應照合約驗過才給畫面。路徑參數或資料來源（mode）換了就重抓，舊的結果不顯示。
 */
export function useGet<T>(path: string, params?: Record<string, string>): GetState<T> {
  const mode = useSyncExternalStore(subscribe, () => getSetting('mode'))
  const [nonce, setNonce] = useState(0)
  // nonce 也算進 key：按「再試一次」時先回到載入中，不留著上一次的錯誤
  const key = JSON.stringify([mode, path, params ?? {}, nonce])
  const [state, setState] = useState<{ key: string; data: T | null; error: Error | null } | null>(null)

  useEffect(() => {
    const ctl = new AbortController()
    const [, p, ps] = JSON.parse(key) as [string, string, Record<string, string>]
    // 已經換了 key（取消了）的舊請求，成功或失敗都不寫回，免得蓋掉新的結果
    api.get<T>(p, { params: ps, signal: ctl.signal }).then(
      (data) => ctl.signal.aborted || setState({ key, data, error: null }),
      (error: Error) => ctl.signal.aborted || setState({ key, data: null, error }),
    )
    return () => ctl.abort()
  }, [key])

  const reload = useCallback(() => setNonce((n) => n + 1), [])
  if (state?.key !== key) return { data: null, error: null, loading: true, reload }
  return { data: state.data, error: state.error, loading: false, reload }
}
