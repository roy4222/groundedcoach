import { useId, useState } from 'react'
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
  | { kind: 'ok'; host: string; commit: string; version: string; guard: 'ok' | 'bad' | 'empty' }
  | { kind: 'unreachable'; why: string }
  | { kind: 'bad_health'; why: string }

const TIMEOUT_MS = 10_000

/**
 * 測試連線：先打 `/api/health`（不用示範碼，看得到主機名與 commit），再帶示範碼打 `/api/limits`
 * 看守門收不收（401＝示範碼不對；其他狀態碼都表示過了守門）。不經 API client：要測的是輸入框裡的值，不管目前在哪個模式。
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
  return { kind: 'ok', host: health.hostname, commit: health.commit, version: health.version, guard }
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
              <p className={result.guard === 'ok' ? 'text-(--gc-status-ok)' : 'text-(--gc-status-fix)'}>
                {result.guard === 'ok' ? t.codeOk : result.guard === 'bad' ? t.codeBad : t.codeEmpty}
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
