import { expect, test } from '@playwright/test'
import { codesOnPage, collectErrors, historyFixture as fixture, screenshot, serveBackendCatalog, useSettings } from './exercises.shared.ts'

// 訓練紀錄頁（mock）：清單來自合約範例檔（contracts/fixtures/history/），不是寫死在畫面裡。
// ROY-765 改成轉播風：每組大數字次數、主要錯誤（中文短名）、時間；旁邊 1 個小人跟著指到的那組換動作。
// 截圖存在 test-results/ 底下（PR 附圖用）。

/** lib/coach/zh.ts 的規則中文名（範例檔用到的幾條）。 */
const RULE_ZH: Record<string, string> = {
  upper_arm_swing: '上臂晃動',
  trunk_swing: '身體借力',
  elbow_flare: '手肘外飄',
  eccentric_fast: '下放太快',
}

for (const user of ['demo_novice', 'demo_injured', 'demo_advanced']) {
  test(`${user}：列出範例的每一組，同一天的排在一起，不出現空狀態`, async ({ page }) => {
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
    const reps = sessions.reduce((n, s) => n + s.reps_counted, 0)
    await expect(page.getByTestId('history-summary')).toContainText(`${sessions.length} sets · ${reps} reps`)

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

    // 每一列：動作、第幾組、次數、主要錯誤（規則 id 與範例一致，且有看得懂的字）、時間
    for (const s of sessions) {
      const row = page.locator(`[data-testid="history-set"][data-session-id="${s.session_id}"]`)
      await expect(row.getByTestId('set-exercise')).toHaveAttribute('data-exercise', s.exercise)
      await expect(row.getByTestId('set-exercise')).not.toBeEmpty()
      await expect(row.getByTestId('set-index')).toHaveText(`Set ${s.set_index}`)
      await expect(row.getByTestId('set-reps')).toHaveText(new RegExp(`^${s.reps_counted}\\s`))
      await expect(row.getByTestId('set-time')).toHaveAttribute('datetime', s.created_at)
      const chips = row.getByTestId('set-error')
      expect(await chips.evaluateAll((els) => els.map((e) => e.dataset.rule))).toEqual(s.top_errors)
      for (const chip of await chips.all()) await expect(chip).not.toBeEmpty()
      if (s.top_errors.length === 0) await expect(row.getByTestId('set-no-errors')).toBeVisible()
      // 沒有報告的那組（還在跑或失敗）不能點，標「沒有報告」
      await expect(row.getByRole('link')).toHaveCount(s.report_available ? 1 : 0)
      await expect(row.getByTestId('set-no-report')).toHaveCount(s.report_available ? 0 : 1)
    }

    if (user === 'demo_novice') await expect(page.getByTestId('set-error').first()).toHaveText('Upper arm swing')
    // 整頁只放 1 個小人（Spec）
    await expect(page.locator('[data-figure]')).toHaveCount(1)
    expect(errors).toEqual([])
  })
}

for (const viewport of [
  { width: 390, height: 844 },
  { width: 1440, height: 900 },
]) {
  test(`中文（${viewport.width}）：依日期分組，主要錯誤是中文短名，沒有英文代號`, async ({ page }, info) => {
    const errors = collectErrors(page)
    await page.setViewportSize(viewport)
    const catalog = await serveBackendCatalog(page)
    const sessions = fixture('demo_injured')
    await useSettings(page, { userId: 'demo_injured', lang: 'zh' })
    await page.goto('/history')

    await expect(page.getByRole('heading', { level: 1 })).toHaveText('訓練紀錄')
    await expect(page.getByTestId('history-set')).toHaveCount(sessions.length)
    for (const s of sessions.slice(0, 6)) {
      const row = page.locator(`[data-testid="history-set"][data-session-id="${s.session_id}"]`)
      await expect(row.getByTestId('set-error')).toHaveText(s.top_errors.map((id) => RULE_ZH[id]))
      await expect(row.getByTestId('set-index')).toHaveText(`第 ${s.set_index} 組`)
    }
    for (const chip of await page.getByTestId('set-error').all()) await expect(chip).not.toHaveText(/[A-Za-z]/)
    await expect(page.getByTestId('history-day').first().locator('h2')).toContainText('組 ·')
    const codes = catalog.exercises.flatMap((e) => [e.id, ...e.common_errors.map((c) => c.rule_id)])
    expect(await codesOnPage(page, codes), '中文介面露出英文代號').toEqual([])

    await expect(page.getByTestId('history-figure')).toContainText('啞鈴二頭彎舉 · 標準動作')
    await expect(page.locator('[data-figure="bicep_curl"] [data-testid="exercise-preview"][data-state="ready"]')).toBeVisible()
    await screenshot(page, info.outputPath(`history-zh-${viewport.width}.png`))
    expect(errors).toEqual([])
  })
}

test('小人跟著指到的那一組換動作（滑鼠移上去、鍵盤 focus）', async ({ page }) => {
  await serveBackendCatalog(page)
  // 範例檔全是彎舉：把第 2 組換成肩推，才看得出小人有沒有跟著換
  const sessions = fixture('demo_novice')
  const press = sessions[1]
  await page.route('**/api/users/*/sessions', async (route) => {
    const response = await route.fetch()
    const json = await response.json()
    json.sessions[1].exercise = 'shoulder_press'
    await route.fulfill({ response, json })
  })
  await useSettings(page, { userId: 'demo_novice' })
  await page.goto('/history')

  const figure = page.getByTestId('history-figure')
  await expect(figure).toHaveAttribute('data-exercise', sessions[0].exercise)
  await page.locator(`[data-testid="history-set"][data-session-id="${press.session_id}"]`).hover()
  await expect(figure).toHaveAttribute('data-exercise', 'shoulder_press')
  await expect(page.locator('[data-figure="shoulder_press"]')).toHaveCount(1)
  await expect(figure).toContainText('Standing dumbbell shoulder press · standard form')
  const curl = sessions.find((s) => s.session_id !== press.session_id && s.report_available)!
  await page.locator(`[data-testid="history-set"][data-session-id="${curl.session_id}"]`).getByRole('link').focus()
  await expect(figure).toHaveAttribute('data-exercise', 'bicep_curl')
  await expect(page.locator('[data-figure]')).toHaveCount(1)
})

test('點一列進到那一組的分析畫面（report 路徑帶 session_id）', async ({ page }) => {
  const target = fixture('demo_novice').find((s) => s.report_available)!
  await useSettings(page, { userId: 'demo_novice' })
  // 記下每一次網址變化，而不是只看最後停在哪（分析畫面沒有時外殼會把路徑轉回首頁）
  const visited: string[] = []
  page.on('framenavigated', (f) => f === page.mainFrame() && visited.push(new URL(f.url()).pathname))
  await page.goto('/history')
  const row = page.locator(`[data-testid="history-set"][data-session-id="${target.session_id}"]`)
  await expect(row.getByRole('link')).toHaveAttribute('href', `/report/${target.session_id}`)
  await row.getByRole('link').click()
  await expect.poll(() => visited).toContain(`/report/${target.session_id}`)
})

test('mock 的 empty 情境：空狀態＋「去練一組」按鈕，不顯示錯誤、也沒有小人', async ({ page }) => {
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
  await expect(page.locator('[data-figure]')).toHaveCount(0)
  await expect(empty.getByRole('link', { name: 'Go train a set' })).toBeVisible()

  // 中文介面同樣的空狀態
  await page.evaluate(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  await page.reload()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('訓練紀錄')
  await expect(empty.getByRole('link', { name: '去練一組' })).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)

  // 按鈕帶去總覽（從那裡開始即時或上傳）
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
