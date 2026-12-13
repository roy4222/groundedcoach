import { useEffect, useId, useState } from 'react'
import { Health } from '@contracts/health'
import { useSetting } from '@/app/user'
import { GUARD_HEADER, GUARD_SCHEME } from '@/lib/api/sources/live'
import { useStrings } from '@/lib/i18n'
import { setSetting } from '@/lib/settings'
import { Section } from '../Choice'
import strings from './backend.strings'

export const order = 30
/** 展示用：收在設定頁最下面的「展示用」收合裡（Spec ROY-754：設定頁不像開發者工具）。 */
export const group = 'demo'

type Result =
  | { kind: 'ok'; host: string; commit: string; version: string; guard: 'ok' | 'bad' | 'empty' | 'none' }
  | { kind: 'unreachable'; why: string }
  | { kind: 'bad_health'; why: string }

const TIMEOUT_MS = 10_000

/**
 * 測試連線：先打 `/api/health`（不用示範碼，看得到主機名與 commit），再帶示範碼打 `/api/limits`
 * 看守門收不收（401＝示範碼不對；其他狀態碼都表示過了守門）。不經 API client：要測的是輸入框裡的值，不管目前在哪個模式。
 * 後端回報不查示範碼（health.auth === 'none'，ROY-784）時不打 /api/limits，guard 回 none。
 */
export async function testBackend(apiBase: string, code: string): Promise<Result> {
  const base = apiBase.trim().replace(/\/+$/, '')
  let res: Response
  try {
    res = await fetch(`${base}/api/health`, { cache: 'no-store', signal: AbortSignal.timeout(TIMEOUT_MS) })
  } catch (error) {
    return { kind: 'unreachable', why: error instanceof Error ? error.message : String(error) }
  }
  let health
  try {
    const parsed = Health.safeParse(await res.json())
    if (!res.ok || !parsed.success) return { kind: 'bad_health', why: `HTTP ${res.status}` }
    health = parsed.data
  } catch {
    return { kind: 'bad_health', why: `HTTP ${res.status}, not JSON` }
  }
  const ok = { kind: 'ok', host: health.hostname, commit: health.commit, version: health.version } as const
  if (health.auth === 'none') return { ...ok, guard: 'none' }
  let guard: 'ok' | 'bad' | 'empty' = 'empty'
  if (code.trim()) {
    try {
      const r = await fetch(`${base}/api/limits`, {
        cache: 'no-store',
        headers: { Accept: 'application/json', [GUARD_HEADER]: `${GUARD_SCHEME} ${code.trim()}` },
        signal: AbortSignal.timeout(TIMEOUT_MS),
      })
      guard = r.status === 401 ? 'bad' : 'ok'
    } catch (error) {
      return { kind: 'unreachable', why: error instanceof Error ? error.message : String(error) }
    }
  }
  return { ...ok, guard }
}

/**
 * 這個後端要不要示範碼（ROY-784）：health 回 auth: none 才回 true；連不上、舊後端（沒有 auth）都當成要。
 * 換網址時先回到「要」，並取消上一個還沒回來的請求，免得新的 health 回來前還留著舊後端的「不用示範碼」。
 */
function useNoCode(apiBase: string): boolean {
  const [noCode, setNoCode] = useState(false)
  useEffect(() => {
    setNoCode(false)
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS) // 不用 AbortSignal.any：舊的 iOS Safari 沒有
    let stale = false
    const base = apiBase.trim().replace(/\/+$/, '')
    fetch(`${base}/api/health`, { cache: 'no-store', signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => !stale && setNoCode(Health.safeParse(j).data?.auth === 'none'))
      .catch(() => !stale && setNoCode(false))
      .finally(() => clearTimeout(timer))
    return () => {
      stale = true
      clearTimeout(timer)
      ctrl.abort()
    }
  }, [apiBase])
  return noCode
}

const fill = (s: string, vars: Record<string, string>) => s.replace(/\{(\w+)\}/g, (m, k: string) => vars[k] ?? m)

/** 設定頁「真後端」區塊：後端網址、示範碼、測試連線。repo 裡只有占位網址。 */
export default function BackendSection() {
  const t = useStrings(strings)
  const apiBase = useSetting('apiBase')
  const accessCode = useSetting('accessCode')
  const ids = { url: useId(), code: useId() }
  const [show, setShow] = useState(false)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Result | null>(null)
  const noCode = useNoCode(apiBase)

  async function test() {
    setBusy(true)
    setResult(null)
    setResult(await testBackend(apiBase, accessCode))
    setBusy(false)
  }

  const field =
    'min-h-(--gc-tap) w-full rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-3) text-(length:--gc-text-sm)'
  return (
    <Section title={t.title} hint={t.hint}>
      <label htmlFor={ids.url} className="text-(length:--gc-text-sm) font-medium">
        {t.url}
      </label>
      <input
        id={ids.url}
        data-testid="backend-url"
        type="url"
        inputMode="url"
        autoComplete="off"
        spellCheck={false}
        placeholder="https://api.example.com"
        value={apiBase}
        onChange={(e) => {
          setResult(null)
          setSetting('apiBase', e.target.value.trim())
        }}
        className={field}
      />
      {noCode ? (
        <p data-testid="backend-no-code" className="text-(length:--gc-text-sm) text-(--gc-muted)">
          {t.noCode}
        </p>
      ) : (
        <>
          <label htmlFor={ids.code} className="text-(length:--gc-text-sm) font-medium">
            {t.code}
          </label>
          <div className="flex gap-(--gc-space-2)">
            <input
              id={ids.code}
              data-testid="backend-code"
              type={show ? 'text' : 'password'}
              autoComplete="off"
              spellCheck={false}
              value={accessCode}
              onChange={(e) => {
                setResult(null)
                setSetting('accessCode', e.target.value.trim())
              }}
              className={field}
            />
            <label className="flex items-center gap-(--gc-space-1) text-(length:--gc-text-sm)">
              <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} />
              {t.show}
            </label>
          </div>
        </>
      )}
      <button
        type="button"
        data-testid="backend-test"
        disabled={busy}
        onClick={() => void test()}
        className="min-h-(--gc-tap) self-start rounded-(--gc-radius) border border-(--gc-accent) px-(--gc-space-4) font-semibold text-(--gc-accent) disabled:opacity-60"
      >
        {busy ? t.testing : t.test}
      </button>
      {result && (
        <div
          role="status"
          data-testid="backend-result"
          data-kind={result.kind}
          data-guard={result.kind === 'ok' ? result.guard : ''}
          className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm) break-words"
        >
          {result.kind === 'ok' && (
            <>
              <p data-testid="backend-host">{fill(t.host, result)}</p>
              <p className={result.guard === 'ok' || result.guard === 'none' ? 'text-(--gc-status-ok)' : 'text-(--gc-status-fix)'}>
                {result.guard === 'none' ? t.noCode : result.guard === 'ok' ? t.codeOk : result.guard === 'bad' ? t.codeBad : t.codeEmpty}
              </p>
            </>
          )}
          {result.kind === 'unreachable' && (
            <p className="text-(--gc-status-fix)">{fill(t.unreachable, { url: apiBase || location.origin, why: result.why })}</p>
          )}
          {result.kind === 'bad_health' && <p className="text-(--gc-status-fix)">{fill(t.badHealth, { why: result.why })}</p>}
        </div>
      )}
    </Section>
  )
}
