import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

// 真後端（live project：要設 E2E_LIVE_API_BASE，通行碼讀 E2E_LIVE_ACCESS_CODE）。
// 後端要先灌好示範歷史（B 區塊 D5b1 的產生器）。畫面上的數字一律跟同一個後端的 API 回應比，不寫死。
// 示範使用者預設 demo_novice，要換設 GC_E2E_USER。

const BASE = (process.env.E2E_LIVE_API_BASE ?? '').replace(/\/+$/, '')
const CODE = process.env.E2E_LIVE_ACCESS_CODE ?? ''
const USER = process.env.GC_E2E_USER ?? 'demo_novice'
const HEADERS: Record<string, string> = CODE ? { Authorization: `Bearer ${CODE}` } : {}
/** 和 features/rest-timer/advice.ts 的 ADVICE_TIMEOUT_MS 一致（e2e 不 import 畫面的程式）。 */
const ADVICE_TIMEOUT_MS = 5000

type Week = {
  week_start: string
  sessions: number
  sets: number
  top_errors: { rule_id: string; count: number }[]
  metrics: { tempo_eccentric_sec: number | null }
}
type HistoryItem = { session_id: string; exercise: string; report_available: boolean }
type Advice = { session_id: string; seconds: number; basis: { velocity_loss_pct: number | null }; reason: { en: string } }
type Level = 'beginner' | 'intermediate' | 'advanced'
type Catalog = { exercises: { id: string; rest_sec_by_level: Record<Level, number> | null }[] }

async function getJson<T>(request: APIRequestContext, path: string): Promise<T> {
  const res = await request.get(BASE + path, { headers: HEADERS })
  expect(res.status(), `GET ${path}`).toBe(200)
  return (await res.json()) as T
}

/** 設定切到 live、指到這個後端、用示範使用者（跟使用者在設定頁切的一樣，存在 localStorage）。 */
async function useLive(page: Page) {
  await page.addInitScript(
    ({ base, code, user }) => {
      const set = (k: string, v: string) => localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
      set('mode', 'live')
      set('apiBase', base)
      set('accessCode', code)
      set('userId', user)
    },
    { base: BASE, code: CODE, user: USER },
  )
}

test.beforeEach(async ({ page }) => {
  expect(BASE, '要設 E2E_LIVE_API_BASE').not.toBe('')
  await useLive(page)
})

test('每週頁：長條、錯誤排名、節奏點的數字等於 API 回的', async ({ page, request }, testInfo) => {
  const { weeks } = await getJson<{ weeks: Week[] }>(request, `/api/users/${USER}/weekly`)
  expect(weeks.length, '後端沒有示範歷史：先跑 D5b1 的產生器').toBeGreaterThan(1)

  await page.goto('/weekly')
  await expect(page.getByTestId('mode-badge')).toHaveAttribute('data-mode', 'live')
  await expect(page.getByTestId('bar')).toHaveCount(weeks.length * 2)
  for (const w of weeks) {
    for (const kind of ['sessions', 'sets'] as const)
      await expect(page.locator(`[data-testid=bar][data-week="${w.week_start}"][data-kind="${kind}"] text`)).toHaveText(
        String(w[kind]),
      )
    await expect(page.locator(`[data-testid=tempo-point][data-week="${w.week_start}"]`)).toHaveAttribute(
      'data-value',
      w.metrics.tempo_eccentric_sec === null ? '' : String(w.metrics.tempo_eccentric_sec),
    )
  }
  const sum = new Map<string, number>()
  for (const w of weeks) for (const e of w.top_errors) sum.set(e.rule_id, (sum.get(e.rule_id) ?? 0) + e.count)
  const ranking = [...sum].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  const items = page.getByTestId('error-rank')
  await expect(items).toHaveCount(ranking.length)
  for (const [i, [rule, count]] of ranking.entries()) {
    await expect(items.nth(i)).toHaveAttribute('data-rule', rule)
    await expect(items.nth(i)).toHaveAttribute('data-count', String(count))
  }
  await page.screenshot({ path: testInfo.outputPath('weekly-live.png'), fullPage: true })
})

test('紀錄頁：筆數等於 API 回的', async ({ page, request }, testInfo) => {
  // 紀錄頁（ROY-678）每一組一列：data-testid="history-set"、data-session-id
  const { sessions } = await getJson<{ sessions: HistoryItem[] }>(request, `/api/users/${USER}/sessions`)
  expect(sessions.length, '後端沒有示範歷史：先跑 D5b1 的產生器').toBeGreaterThan(0)
  await page.goto('/history')
  const rows = page.getByTestId('history-set')
  await expect(rows).toHaveCount(sessions.length)
  expect((await rows.evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.sessionId))).sort()).toEqual(
    sessions.map((s) => s.session_id).sort(),
  )
  await page.screenshot({ path: testInfo.outputPath('history-live.png'), fullPage: true })
})

/** 從紀錄裡找速度衰退最接近 target% 的一場（要有報告、算得出衰退）。 */
async function sessionNear(request: APIRequestContext, target: number) {
  const { sessions } = await getJson<{ sessions: HistoryItem[] }>(request, `/api/users/${USER}/sessions`)
  const scored: { item: HistoryItem; advice: Advice; loss: number }[] = []
  for (const item of sessions.filter((s) => s.report_available)) {
    const advice = await getJson<Advice>(request, `/api/sessions/${encodeURIComponent(item.session_id)}/rest`)
    if (advice.basis.velocity_loss_pct !== null) scored.push({ item, advice, loss: advice.basis.velocity_loss_pct })
  }
  scored.sort((a, b) => Math.abs(a.loss - target) - Math.abs(b.loss - target))
  const best = scored[0]
  expect(best, `示範歷史裡沒有算得出速度衰退的場次`).toBeDefined()
  expect(Math.abs(best!.loss - target), `最接近 ${target}% 的是 ${best!.loss}%`).toBeLessThanOrEqual(5)
  return best!
}

async function startRestOnReport(page: Page, item: HistoryItem) {
  await page.goto(`/report/${encodeURIComponent(item.session_id)}?exercise=${item.exercise}`)
  await page.getByTestId('rest-start').click()
  // 建議逾時的情境要等到放棄（ADVICE_TIMEOUT_MS）才開始倒數
  await expect(page.getByTestId('rest-timer')).toHaveAttribute('data-phase', 'running', {
    timeout: ADVICE_TIMEOUT_MS + 5000,
  })
}

test('速度衰退 10% 與 30% 的兩場：倒數起始秒數不同，畫面顯示理由', async ({ page, request }, testInfo) => {
  const low = await sessionNear(request, 10)
  const high = await sessionNear(request, 30)
  expect(low.advice.seconds, '兩場的建議秒數要不同').not.toBe(high.advice.seconds)

  for (const [name, s] of [
    ['loss10', low],
    ['loss30', high],
  ] as const) {
    await startRestOnReport(page, s.item)
    const reason = page.getByTestId('rest-reason')
    await expect(reason).toHaveAttribute('data-source', 'advice')
    await expect(reason).toHaveAttribute('data-sec', String(s.advice.seconds))
    await expect(reason).toHaveText(s.advice.reason.en)
    const left = Number(await page.getByTestId('rest-remaining').getAttribute('data-sec'))
    expect(left).toBeLessThanOrEqual(s.advice.seconds)
    expect(left).toBeGreaterThan(s.advice.seconds - 5)
    await page.screenshot({ path: testInfo.outputPath(`rest-${name}-${s.advice.seconds}s.png`) })
    await page.getByRole('button', { name: 'Close rest timer' }).click()
  }
})

/** 退回預設時該用的秒數：目錄裡這個動作、這個使用者程度的 rest_sec_by_level。 */
async function defaultSeconds(request: APIRequestContext, exercise: string): Promise<number> {
  const catalog = await getJson<Catalog>(request, '/api/exercises')
  const { level } = await getJson<{ level: Level }>(request, `/api/users/${USER}/profile`)
  const sec = catalog.exercises.find((e) => e.id === exercise)?.rest_sec_by_level?.[level]
  expect(sec, `目錄裡 ${exercise} 沒有 ${level} 的休息秒數`).toBeDefined()
  return sec!
}

for (const failure of ['404', 'timeout'] as const)
  test(`休息建議端點${failure === '404' ? '回 404' : '逾時'}：退回目錄的預設秒數並標「預設值」`, async ({ page, request }) => {
    const { sessions } = await getJson<{ sessions: HistoryItem[] }>(request, `/api/users/${USER}/sessions`)
    const item = sessions.find((s) => s.report_available)
    expect(item, '示範歷史裡沒有有報告的場次').toBeDefined()
    const expected = await defaultSeconds(request, item!.exercise)

    await page.route('**/api/sessions/*/rest', async (route) => {
      if (failure === '404')
        return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'e2e: no advice' } } })
      await new Promise((r) => setTimeout(r, ADVICE_TIMEOUT_MS + 2000))
      await route.abort().catch(() => {}) // 前端早就放棄了
    })
    await startRestOnReport(page, item!)
    const reason = page.getByTestId('rest-reason')
    await expect(reason).toHaveAttribute('data-source', 'default')
    await expect(reason).toHaveAttribute('data-sec', String(expected))
    await expect(reason).toContainText('Default')
    const left = Number(await page.getByTestId('rest-remaining').getAttribute('data-sec'))
    expect(left).toBeLessThanOrEqual(expected)
  })
