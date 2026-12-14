import { expect, test } from '@playwright/test'
import { backendCatalog, codesOnPage, collectErrors, screenshot, serveBackendCatalog, useSettings } from './exercises.shared.ts'

// ROY-765 動作庫（/exercises，mock）：目錄的可用動作每個一張卡（小人、拍法、常見錯誤、即時／上傳），即將推出的卡沒有按鈕。
// 截圖存在 test-results/ 底下（PR 附圖用）。

const CARD = 'article[data-exercise]:not([data-coming-soon])'
const SOON = 'article[data-exercise][data-coming-soon]'

for (const viewport of [
  { width: 390, height: 844 },
  { width: 1440, height: 900 },
]) {
  test(`真後端的目錄（${viewport.width}）：5 張可用卡各有即時、上傳；弓箭步、深蹲、扶牆挺身是即將推出卡、沒有按鈕；小人不超過 6 個`, async ({ page }, info) => {
    await page.setViewportSize(viewport)
    const errors = collectErrors(page)
    const catalog = await serveBackendCatalog(page)
    const available = catalog.exercises.filter((e) => e.status === 'available').map((e) => e.id)
    // 前提（Spec）：5 個可用動作，lunge、squat、wall_push_up 是即將推出（ROY-785 上架前，照資料夾名排序）；後端資料夾改了，這裡先紅，不是畫面的錯
    expect(available).toHaveLength(5)
    expect(catalog.exercises.filter((e) => e.status === 'coming_soon').map((e) => e.id)).toEqual(['lunge', 'squat', 'wall_push_up'])

    await page.goto('/exercises')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Exercises')
    const cards = page.locator(CARD)
    await expect(cards.first()).toBeVisible()
    await expect(cards).toHaveCount(5)
    expect(await cards.evaluateAll((els) => els.map((el) => el.getAttribute('data-exercise')))).toEqual(available)
    for (const id of available) {
      const card = page.locator(`${CARD}[data-exercise="${id}"]`)
      await expect(card.getByRole('link', { name: 'Live' })).toHaveAttribute('href', `/live/${id}`)
      await expect(card.getByRole('link', { name: 'Upload' })).toHaveAttribute('href', `/upload/${id}`)
      await expect(card.locator('[data-figure]')).toHaveCount(1)
      const entry = catalog.exercises.find((e) => e.id === id)!
      await expect(card.getByRole('heading', { level: 2 })).toHaveText(entry.name.en)
      expect(await card.getByTestId('exercise-errors').locator('li').evaluateAll((els) => els.map((e) => e.dataset.rule))).toEqual(
        entry.common_errors.map((c) => c.rule_id),
      )
    }
    // 彎舉有動作檔：卡上的小人真的畫出來（其他動作的動作檔由 ROY-641 補；沒有的顯示「Demo coming soon」）
    await expect(page.locator('[data-figure="bicep_curl"] [data-testid="exercise-preview"][data-state="ready"]')).toBeVisible()
    await expect(page.locator(`${CARD}[data-exercise="bicep_curl"]`).getByTestId('exercise-views')).toHaveText('Film from: Side / 45° angle')

    // 即將推出：lunge、squat、wall_push_up 三張，名字不是代號，沒有任何按鈕或連結，也沒有小人
    const soon = page.locator(SOON)
    await expect(soon).toHaveCount(3)
    expect(await soon.evaluateAll((els) => els.map((el) => el.getAttribute('data-exercise')))).toEqual(['lunge', 'squat', 'wall_push_up'])
    await expect(soon.getByRole('heading', { level: 2 })).toHaveText(['Lunge', 'Squat', 'Wall push-up'])
    for (const card of await soon.all()) await expect(card).toContainText('Coming soon')
    await expect(soon.getByRole('link')).toHaveCount(0)
    await expect(soon.getByRole('button')).toHaveCount(0)
    await expect(soon.locator('[data-figure]')).toHaveCount(0)

    // 整頁的小人＝5（Spec 上限 6）；WebGL 畫布不會比小人多
    await expect(page.locator('[data-figure]')).toHaveCount(5)
    expect(await page.locator('canvas').count()).toBeLessThanOrEqual(6)
    await screenshot(page, info.outputPath(`exercises-en-${viewport.width}.png`))

    // 中文：動作名、常見錯誤是中文短名（lib/coach/zh.ts），即將推出的是「弓箭步」「深蹲」「扶牆挺身」；畫面上沒有英文代號
    await page.evaluate(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
    await page.reload()
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('動作庫')
    await expect(page.locator(`${CARD}[data-exercise="bicep_curl"]`).getByRole('link', { name: '即時' })).toBeVisible()
    await expect(page.locator(`${CARD}[data-exercise="bicep_curl"]`).getByTestId('exercise-errors').locator('li')).toHaveText([
      '上臂晃動',
      '身體借力',
      '手肘外飄',
      '下放太快',
    ])
    await expect(soon.getByRole('heading', { level: 2 })).toHaveText(['弓箭步', '深蹲', '扶牆挺身'])
    for (const card of await soon.all()) await expect(card).toContainText('即將推出')
    const codes = catalog.exercises.flatMap((e) => [e.id, ...e.common_errors.map((c) => c.rule_id)])
    expect(await codesOnPage(page, codes), '中文介面露出英文代號').toEqual([])
    await expect(page.locator('[data-figure="bicep_curl"] [data-testid="exercise-preview"][data-state="ready"]')).toBeVisible()
    await screenshot(page, info.outputPath(`exercises-zh-${viewport.width}.png`))
    expect(errors).toEqual([])
  })
}

test('mock 原樣：只有彎舉可用，其他 4 個是沒有按鈕的即將推出卡', async ({ page }) => {
  const { exercises } = (await (await page.request.get('/api/exercises')).json()) as { exercises: { id: string; status: string }[] }
  const available = exercises.filter((e) => e.status === 'available').map((e) => e.id)
  const soon = exercises.filter((e) => e.status !== 'available').map((e) => e.id)
  expect(soon.length, 'mock 目錄沒有即將推出的動作，這支就驗不到').toBeGreaterThan(0)

  await page.goto('/exercises')
  await expect(page.locator(CARD).first()).toBeVisible()
  expect(await page.locator(CARD).evaluateAll((els) => els.map((el) => el.getAttribute('data-exercise')))).toEqual(available)
  expect(await page.locator(SOON).evaluateAll((els) => els.map((el) => el.getAttribute('data-exercise')))).toEqual(soon)
  await expect(page.locator(SOON).getByRole('link')).toHaveCount(0)
  await expect(page.locator(SOON).getByRole('button')).toHaveCount(0)
  await expect(page.locator('[data-figure]')).toHaveCount(available.length)
})

test('網址帶 #動作：捲到那張卡並標出來', async ({ page }) => {
  await serveBackendCatalog(page)
  await page.goto('/exercises#shoulder_press')
  const card = page.locator(`${CARD}[data-exercise="shoulder_press"]`)
  await expect(card).toHaveAttribute('data-selected', 'true')
  await expect(card).toBeInViewport()
  await expect(page.locator('article[data-selected="true"]')).toHaveCount(1)
  // 390 寬時肩推是第 5 張：真的有捲（頁首那張彎舉卡已經看不到）
  await expect(page.locator(`${CARD}[data-exercise="bent_over_row"]`)).not.toBeInViewport()
})

test('目錄讀不到：顯示錯誤與重試，按了重抓', async ({ page }) => {
  await page.route('**/api/exercises', (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('scenario', 'unreachable')
    return route.continue({ url: url.toString() })
  })
  await page.goto('/exercises')
  await expect(page.getByRole('alert')).toContainText("Couldn't load the exercise list")
  await page.unroute('**/api/exercises')
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.locator(CARD).first()).toBeVisible()
})

test('中文介面：mock 目錄的名稱照目錄，即將推出的不露代號', async ({ page }) => {
  await useSettings(page, { lang: 'zh' })
  await page.goto('/exercises')
  await expect(page.locator(CARD).first()).toBeVisible()
  const codes = backendCatalog().exercises.map((e) => e.id)
  expect(await codesOnPage(page, codes)).toEqual([])
})
