import { expect, test } from '@playwright/test'
import { codesOnPage, collectErrors, historyFixture, screenshot, serveBackendCatalog, useSettings } from './exercises.shared.ts'

// ROY-765 總覽（/，mock）：大小人輪流示範＋即時／上傳兩顆大按鈕、三個大數字（組數、次數、最常要改）、最近 4 組。
// 期望值從合約的紀錄範例檔（contracts/fixtures/history/）算，不寫死。截圖存在 test-results/ 底下（PR 附圖用）。

/** 最常要改：每組的 top_errors 各算一次，最多組的那條（同票取比較近的）。 */
function topError(sessions: ReturnType<typeof historyFixture>): [string, number] {
  const counts = new Map<string, number>()
  for (const s of sessions) for (const id of new Set(s.top_errors)) counts.set(id, (counts.get(id) ?? 0) + 1)
  return [...counts].reduce((best, e) => (e[1] > best[1] ? e : best))
}

for (const viewport of [
  { width: 390, height: 844 },
  { width: 1440, height: 900 },
]) {
  test(`demo_novice（${viewport.width}）：三個大數字、最近 4 組、即時／上傳大按鈕、整頁 1 個小人`, async ({ page }, info) => {
    await page.setViewportSize(viewport)
    const errors = collectErrors(page)
    const catalog = await serveBackendCatalog(page)
    const sessions = historyFixture('demo_novice')
    const [top, topCount] = topError(sessions)
    expect(sessions.length).toBeGreaterThan(4)
    await useSettings(page, { userId: 'demo_novice' })
    await page.goto('/')

    await expect(page.getByTestId('stat-sets')).toHaveText(new RegExp(`^Sets\\s*${sessions.length}$`))
    const reps = sessions.reduce((n, s) => n + s.reps_counted, 0)
    await expect(page.getByTestId('stat-reps')).toHaveText(new RegExp(`^Reps\\s*${reps}\\s*reps$`))
    await expect(page.getByTestId('stat-top')).toHaveAttribute('data-rule', top)
    await expect(page.getByTestId('stat-top')).toContainText('Upper arm swing')
    await expect(page.getByTestId('stat-top')).toContainText(`in ${topCount} sets`)

    // 最近 4 組：照紀錄的新到舊；有報告的點了開報告，沒有的不能點
    const rows = page.getByTestId('recent-set')
    await expect(rows).toHaveCount(4)
    expect(await rows.evaluateAll((els) => els.map((e) => e.dataset.sessionId))).toEqual(sessions.slice(0, 4).map((s) => s.session_id))
    for (const s of sessions.slice(0, 4)) {
      const row = page.locator(`[data-testid="recent-set"][data-session-id="${s.session_id}"]`)
      await expect(row.getByTestId('set-reps')).toHaveText(new RegExp(`^${s.reps_counted}\\s`))
      expect(await row.getByTestId('set-error').evaluateAll((els) => els.map((e) => e.dataset.rule))).toEqual(s.top_errors)
      if (s.report_available) await expect(row.getByRole('link')).toHaveAttribute('href', `/report/${s.session_id}`)
      else await expect(row.getByTestId('set-no-report')).toBeVisible()
    }
    await expect(page.getByRole('link', { name: 'All history' })).toHaveAttribute('href', '/history')

    // 兩顆大按鈕先選動作（/live、/upload 的選動作畫面）
    await expect(page.getByRole('link', { name: 'Live training' })).toHaveAttribute('href', '/live')
    await expect(page.getByRole('link', { name: 'Upload a video' })).toHaveAttribute('href', '/upload')
    // 整頁只有 hero 的 1 個小人；短條一個動作一條
    await expect(page.locator('[data-figure]')).toHaveCount(1)
    const available = catalog.exercises.filter((e) => e.status === 'available')
    await expect(page.getByTestId('hero').getByRole('button', { name: /^Show: / })).toHaveCount(available.length)
    await screenshot(page, info.outputPath(`home-en-${viewport.width}.png`))

    // 中文：最常要改、最近幾組的錯誤都是中文短名；畫面上沒有英文代號
    await page.evaluate(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
    await page.reload()
    await expect(page.getByTestId('stat-top')).toContainText('上臂晃動')
    await expect(page.getByTestId('stat-top')).toContainText(`${topCount} 組有`)
    await expect(page.getByTestId('recent-set').first().getByTestId('set-error')).toHaveText(['上臂晃動'])
    await expect(page.getByRole('link', { name: '即時訓練' })).toBeVisible()
    const codes = catalog.exercises.flatMap((e) => [e.id, ...e.common_errors.map((c) => c.rule_id)])
    expect(await codesOnPage(page, codes), '中文介面露出英文代號').toEqual([])
    // 拿「點短條」把大小人停在有動作檔的彎舉再截圖（其他動作的動作檔由 ROY-641 補）
    await page.getByTestId('hero').getByRole('button', { name: '示範：啞鈴二頭彎舉' }).click()
    await expect(page.locator('[data-figure="bicep_curl"] [data-testid="exercise-preview"][data-state="ready"]')).toBeVisible()
    await screenshot(page, info.outputPath(`home-zh-${viewport.width}.png`))
    expect(errors).toEqual([])
  })
}

test('大小人每 6 秒換下一個動作；點短條就停在那個動作', async ({ page }) => {
  await page.clock.install()
  const catalog = await serveBackendCatalog(page)
  const ids = catalog.exercises.filter((e) => e.status === 'available').map((e) => e.id)
  await page.goto('/')
  const hero = page.getByTestId('hero-exercise')
  await expect(hero).toHaveAttribute('data-exercise', ids[0])
  await page.clock.fastForward(6_000)
  await expect(hero).toHaveAttribute('data-exercise', ids[1])
  await expect(page.locator(`[data-figure="${catalog.exercises.find((e) => e.id === ids[1])!.motion_id ?? ids[1]}"]`)).toHaveCount(1)
  await page.clock.fastForward(6_000)
  await expect(hero).toHaveAttribute('data-exercise', ids[2])

  // 點第 4 條：換成那個動作，之後不再自己換
  const pick = page.getByTestId('hero').getByRole('button', { name: /^Show: / }).nth(3)
  await pick.click()
  await expect(hero).toHaveAttribute('data-exercise', ids[3])
  await expect(pick).toHaveAttribute('aria-pressed', 'true')
  await page.clock.fastForward(18_000)
  await expect(hero).toHaveAttribute('data-exercise', ids[3])
  await expect(page.locator('[data-figure]')).toHaveCount(1)
})

test('新使用者（沒有紀錄）：數字是 0、最常要改是「—」，最近幾組寫還沒有紀錄', async ({ page }) => {
  const errors = collectErrors(page)
  await useSettings(page, { userId: 'brand_new_user' })
  await page.goto('/')
  await expect(page.getByTestId('recent-empty')).toBeVisible()
  await expect(page.getByTestId('stat-sets')).toHaveText(/^Sets\s*0$/)
  await expect(page.getByTestId('stat-reps')).toHaveText(/^Reps\s*0\s*reps$/)
  await expect(page.getByTestId('stat-top')).toHaveText(/^Most to fix\s*—\s*Nothing flagged yet$/)
  await expect(page.getByTestId('recent-set')).toHaveCount(0)
  expect(errors).toEqual([])
})

test('紀錄讀不到（後端回 502）：最近幾組顯示錯誤代碼與重試，按了重抓', async ({ page }) => {
  await page.route('**/api/users/*/sessions', (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('scenario', 'unreachable')
    return route.continue({ url: url.toString() })
  })
  await useSettings(page, { userId: 'demo_novice' })
  await page.goto('/')
  await expect(page.getByRole('alert')).toContainText('http_502')
  await expect(page.getByTestId('stat-sets')).toHaveText(/^Sets\s*—$/)

  await page.unroute('**/api/users/*/sessions')
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByTestId('recent-set')).toHaveCount(4)
})

/**
 * ROY-783：Coach G 在首頁打招呼。第一次使用時請使用者花一分鐘填資料，可以按「之後再說」（記在這個瀏覽器，重新整理不再問）；
 * 之後就是「今天練什麼？」。不是對話框，不擋畫面。
 */
test('Coach G：第一次請你填資料，按「之後再說」就不再問；「去填」進 /profile', async ({ page }) => {
  await page.goto('/')
  const coach = page.getByTestId('home-coach')
  await expect(coach).toHaveAttribute('data-kind', 'profile-ask')
  await expect(coach.getByTestId('coach-g')).toBeVisible()
  await expect(coach.getByTestId('coach-text')).toHaveText('Take a minute to tell me about yourself, so my tips fit you better.')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await coach.getByRole('button', { name: 'Maybe later' }).click()
  await expect(coach).toHaveAttribute('data-kind', 'hello')
  await expect(coach.getByTestId('coach-text')).toHaveText('What are we training today?')
  await page.reload()
  await expect(page.getByTestId('home-coach')).toHaveAttribute('data-kind', 'hello')

  // 換一個新的瀏覽器狀態：按「去填」進 /profile，回首頁也不再問
  await page.evaluate(() => localStorage.removeItem('gc.coach.profileAsk'))
  await page.reload()
  await page.getByTestId('home-coach').getByRole('link', { name: 'Fill it in' }).click()
  await expect(page).toHaveURL(/\/profile$/)
  await page.goto('/')
  await expect(page.getByTestId('home-coach')).toHaveAttribute('data-kind', 'hello')
})
