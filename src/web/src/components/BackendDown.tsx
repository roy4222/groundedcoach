import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router'
import { useSetting } from '@/app/user'
import { defineStrings, useStrings } from '@/lib/i18n'
import { getSetting, setSetting } from '@/lib/settings'

/** 每幾毫秒問一次 /api/health（不用示範碼）；每次最多等幾毫秒。兩者相加 < 10 秒：後端掛了 10 秒內一定看得到提示。 */
export const CHECK_EVERY_MS = 3000
export const CHECK_TIMEOUT_MS = 4000

const strings = defineStrings({
  en: {
    title: "Can't reach the backend",
    body: 'The analysis server is not answering. You can keep trying, or switch to a replay of a recorded run.',
    toReplay: 'Switch to replay',
    retry: 'Try again',
    timeout: 'no answer in {s} s',
    network: 'network error',
    http: 'HTTP {status}',
  },
  zh: {
    title: '連不上後端',
    body: '分析伺服器沒有回應。可以再試一次，或改用重播（播一場錄好的紀錄）。',
    toReplay: '改用重播',
    retry: '再試一次',
    timeout: '{s} 秒沒有回應',
    network: '網路錯誤',
    http: 'HTTP {status}',
  },
})

export type Probe = { ok: true } | { ok: false; why: 'timeout' | 'network' | 'http'; status?: number }

/** 打一次 `<apiBase>/api/health`。5xx（入口在、後端掛了，例 Cloudflare 502／530）也算連不上；4xx 不算。 */
export async function probeHealth(apiBase: string, timeoutMs = CHECK_TIMEOUT_MS): Promise<Probe> {
  const url = `${apiBase.replace(/\/+$/, '')}/api/health`
  try {
    const res = await fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(timeoutMs) })
    return res.status >= 500 ? { ok: false, why: 'http', status: res.status } : { ok: true }
  } catch (error) {
    return { ok: false, why: (error as Error)?.name === 'TimeoutError' ? 'timeout' : 'network' }
  }
}

/**
 * 真後端（live）模式下一直看著後端：連不上就顯示提示，可以一鍵改用重播。
 * 其他模式不打任何請求。恢復後提示自己消失。
 */
export default function BackendDown() {
  const t = useStrings(strings)
  const mode = useSetting('mode')
  const apiBase = useSetting('apiBase')
  const navigate = useNavigate()
  const [tick, setTick] = useState(0)
  // 換了模式、網址或按了重試就重新看（舊的結果不算）
  const key = `${mode}|${apiBase}|${tick}`
  const [down, setDown] = useState<{ key: string; probe: Probe; since: number } | null>(null)

  useEffect(() => {
    if (mode !== 'live') return
    let alive = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const check = async () => {
      if (document.visibilityState !== 'hidden') {
        const probe = await probeHealth(apiBase)
        if (!alive) return
        setDown((d) => (probe.ok ? null : d?.key === key ? d : { key, probe, since: Date.now() }))
      }
      if (alive) timer = setTimeout(check, CHECK_EVERY_MS)
    }
    void check()
    return () => {
      alive = false
      clearTimeout(timer)
    }
  }, [mode, apiBase, key])

  if (mode !== 'live' || !down || down.key !== key) return null
  const p = down.probe
  const why = p.ok
    ? ''
    : p.why === 'timeout'
      ? t.timeout.replace('{s}', String(CHECK_TIMEOUT_MS / 1000))
      : p.why === 'http'
        ? t.http.replace('{status}', String(p.status))
        : t.network
  return (
    <div
      role="alert"
      data-testid="backend-down"
      data-since={down.since}
      className="fixed inset-x-(--gc-space-3) top-(--gc-space-3) z-50 mx-auto flex max-w-(--gc-content-max) flex-col gap-(--gc-space-2) rounded-(--gc-radius) border border-(--gc-status-fix) bg-(--gc-status-fix-bg) p-(--gc-space-4) text-(length:--gc-text-sm) text-(--gc-fg) shadow-lg"
    >
      <p className="font-semibold">{t.title}</p>
      <p>
        {t.body} <span className="text-(--gc-muted)">({why})</span>
      </p>
      <div className="flex flex-wrap gap-(--gc-space-2)">
        <button
          type="button"
          data-testid="switch-to-replay"
          onClick={() => {
            setSetting('mode', 'replay')
            navigate('/replay')
          }}
          className="min-h-(--gc-tap) rounded-(--gc-radius) bg-(--gc-accent) px-(--gc-space-4) font-semibold text-(--gc-accent-fg)"
        >
          {t.toReplay}
        </button>
        <button
          type="button"
          onClick={() => {
            if (getSetting('mode') === 'live') setTick((n) => n + 1)
          }}
          className="min-h-(--gc-tap) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-4) font-semibold"
        >
          {t.retry}
        </button>
      </div>
    </div>
  )
}
