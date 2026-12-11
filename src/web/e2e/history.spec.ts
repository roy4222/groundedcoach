import { readFileSync } from 'node:fs'
import path from 'node:path'
import { expect, test, type Page } from '@playwright/test'

// 訓練紀錄頁（mock）：清單來自合約範例檔（contracts/fixtures/history/），不是寫死在畫面裡。
// 截圖存在 test-results/ 底下（PR 附圖用）。

type Session = {
  session_id: string
  created_at: string
  workout_date: string
  exercise: string
  set_index: number
  reps_counted: number
  top_errors: string[]
  report_available: boolean
}

const FIXTURES = path.join(import.meta.dirname, '../../../contracts/fixtures/history')
const fixture = (user: string): Session[] =>
  JSON.parse(readFileSync(path.join(FIXTURES, `${user}.json`), 'utf8')).sessions

/** 在 app 開起來之前就把設定寫進瀏覽器（userId、語言）。 */
async function useSettings(page: Page, settings: Record<string, string>) {
  await page.addInitScript((s) => {
    for (const [key, value] of Object.entries(s)) localStorage.setItem(`gc.settings.${key}`, JSON.stringify(value))
  }, settings)
}

function collectErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  return errors
}

for (const user of ['demo_novice', 'demo_injured', 'demo_advanced']) {
  test(`${user}：列出範例的每一組，同一天的排在一起，不出現空狀態`, async ({ page }, testInfo) => {
    const errors = collectErrors(page)
    const sessions = fixture(user)
    expect(sessions.length).toBeGreaterThan(0)
    await useSettings(page, { userId: user })
    await page.goto('/history')

    await expect(page.getByRole('heading', { level: 1 })).toHaveText('History')
    const rows = page.getByTestId('history-set')
    await expect(rows).toHaveCount(sessions.length)
    await expect(page.getByTestId('history-empty')).toHaveCount(0)
    await expect(page.getByRole('alert')).toHaveCount(0)

    // 一天一區，日期新到舊；每區剛好是範例裡那天的每一組，照練的先後（created_at 舊到新）
    const dates = [...new Set(sessions.map((s) => s.workout_date))].toSorted().toReversed()
    const days = page.getByTestId('history-day')
    await expect(days).toHaveCount(dates.length)
    expect(await days.locator('h2 time').evaluateAll((els) => els.map((e) => e.getAttribute('datetime')))).toEqual(dates)
    for (const [i, date] of dates.entries()) {
      const ids = sessions
        .filter((s) => s.workout_date === date)
        .toSorted((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
        .map((s) => s.session_id)
      const inDay = await days.nth(i).getByTestId('history-set').evaluateAll((els) => els.map((e) => e.dataset.sessionId))
      expect(inDay).toEqual(ids)
      await expect(days.nth(i).locator('h2')).toContainText(ids.length === 1 ? '1 set ·' : `${ids.length} sets ·`)
    }

    // 每一列：動作、第幾組、次數、常見錯誤（規則 id 與範例一致，且有看得懂的字）
    for (const s of sessions) {
      const row = page.locator(`[data-testid="history-set"][data-session-id="${s.session_id}"]`)
      await expect(row.getByTestId('set-exercise')).toHaveAttribute('data-exercise', s.exercise)
      await expect(row.getByTestId('set-exercise')).not.toBeEmpty()
      await expect(row.getByTestId('set-index')).toHaveText(`Set ${s.set_index}`)
      await expect(row.getByTestId('set-reps')).toHaveText(`${s.reps_counted} rep${s.reps_counted === 1 ? '' : 's'}`)
      const chips = row.getByTestId('set-error')
      expect(await chips.evaluateAll((els) => els.map((e) => e.dataset.rule))).toEqual(s.top_errors)
      for (const chip of await chips.all()) await expect(chip).not.toBeEmpty()
      if (s.top_errors.length === 0) await expect(row.getByTestId('set-no-errors')).toBeVisible()
      // 沒有報告的那組（還在跑或失敗）不能點，標「沒有報告」
      await expect(row.getByRole('link')).toHaveCount(s.report_available ? 1 : 0)
      await expect(row.getByTestId('set-no-report')).toHaveCount(s.report_available ? 0 : 1)
    }

    if (user === 'demo_novice') {
      await expect(page.getByTestId('set-error').first()).toHaveText('Upper arm swing')
      await page.screenshot({ path: testInfo.outputPath('history-data-390.png'), fullPage: true })
    }
    expect(errors).toEqual([])
  })
}

test('點一列進到那一組的分析畫面（report 路徑帶 session_id）', async ({ page }) => {
  const target = fixture('demo_novice').find((s) => s.report_available)!
  await useSettings(page, { userId: 'demo_novice' })
  // 分析畫面（D8a8）還沒做時，外殼會把不存在的路徑轉回首頁；所以記下每一次網址變化，而不是只看最後停在哪。
  const visited: string[] = []
  page.on('framenavigated', (f) => f === page.mainFrame() && visited.push(new URL(f.url()).pathname))
  await page.goto('/history')
  const row = page.locator(`[data-testid="history-set"][data-session-id="${target.session_id}"]`)
  await expect(row.getByRole('link')).toHaveAttribute('href', `/report/${target.session_id}`)
  await row.getByRole('link').click()
  await expect.poll(() => visited).toContain(`/report/${target.session_id}`)
})

test('mock 的 empty 情境：空狀態＋「去練一組」按鈕，不顯示錯誤', async ({ page }, testInfo) => {
  const errors = collectErrors(page)
  // 同一位有資料的示範使用者，只把請求換成 empty 情境：空狀態只能來自回應，不是因為換了人。
  await page.route('**/api/users/*/sessions', (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('scenario', 'empty')
    return route.continue({ url: url.toString() })
  })
  await useSettings(page, { userId: 'demo_novice' })
  const response = page.waitForResponse((r) => /\/api\/users\/[^/]+\/sessions/.test(r.url()))
  await page.goto('/history')
  const res = await response
  expect(res.status()).toBe(200)
  expect((await res.json()).sessions).toEqual([])

  const empty = page.getByTestId('history-empty')
  await expect(empty).toBeVisible()
  await expect(page.getByTestId('history-set')).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  const go = empty.getByRole('link', { name: 'Go train a set' })
  await expect(go).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('history-empty-390.png'), fullPage: true })

  // 中文介面同樣的空狀態
  await page.evaluate(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  await page.reload()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('訓練紀錄')
  await expect(empty.getByRole('link', { name: '去練一組' })).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)

  // 按鈕帶去首頁（選動作、開始練）
  await empty.getByRole('link', { name: '去練一組' }).click()
  await expect(page).toHaveURL(/\/$/)
  expect(errors).toEqual([])
})

test('mock 的 unreachable 情境（後端回 502）：顯示錯誤與重試、不顯示空狀態；按重試會重抓', async ({ page }) => {
  await page.route('**/api/users/*/sessions', (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('scenario', 'unreachable')
    return route.continue({ url: url.toString() })
  })
  await useSettings(page, { userId: 'demo_novice' })
  await page.goto('/history')
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page.getByRole('alert')).toContainText('http_502')
  await expect(page.getByTestId('history-empty')).toHaveCount(0)

  // 後端恢復後按重試：重抓一次，列出清單、錯誤消失
  await page.unroute('**/api/users/*/sessions')
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByTestId('history-set')).toHaveCount(fixture('demo_novice').length)
  await expect(page.getByRole('alert')).toHaveCount(0)
})
