import { expect, test, type Page } from '@playwright/test'

// 首頁（mock：同源 Worker 回合約範例檔）。截圖存在 test-results/ 底下（PR 附圖用）。
// ROY-755 從 home-profile.spec.ts 拆出來；首頁改版（T6a）只改這支。
const SIZES = [
  { width: 390, height: 844 },
  { width: 1280, height: 800 },
]

function noErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  return errors
}

for (const viewport of SIZES) {
  test.describe(`首頁 ${viewport.width}×${viewport.height}`, () => {
    test.use({ viewport })

    test('清單來自目錄：可用的能點、即將推出的分開列且不能點', async ({ page }, testInfo) => {
      const errors = noErrors(page)
      await page.goto('/')

      // 期望值從同一個端點讀，範例檔加動作不用改測試
      const { exercises } = (await (await page.request.get('/api/exercises')).json()) as {
        exercises: { status: string; name: { en: string } }[]
      }
      const names = (available: boolean) => exercises.filter((e) => (e.status === 'available') === available).map((e) => e.name.en)
      expect(names(true)).toContain('Dumbbell biceps curl')
      expect(names(false).length).toBeGreaterThan(0)
      await expect(page.getByTestId('exercises-available').getByRole('link')).toHaveCount(names(true).length)
      for (const [i, name] of names(true).entries())
        await expect(page.getByTestId('exercises-available').getByRole('link').nth(i)).toContainText(name)
      const soon = page.getByTestId('exercises-coming-soon')
      await expect(soon.getByRole('listitem')).toHaveCount(names(false).length)
      await expect(soon.getByRole('listitem')).toContainText(names(false)) // 每一列依序含名稱（另有「即將推出」標籤）
      await expect(soon.getByRole('link')).toHaveCount(0)
      await page.screenshot({ path: testInfo.outputPath(`home-${viewport.width}.png`), fullPage: true })

      expect(errors).toEqual([])
    })
  })
}

test('清單來自資料：mock 換成只有一個動作的情境，首頁只剩一張卡', async ({ page }) => {
  await page.route('**/api/exercises', (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('scenario', 'one_exercise')
    return route.continue({ url: url.toString() })
  })
  await page.goto('/')
  await expect(page.getByTestId('exercises-available').getByRole('listitem')).toHaveCount(1)
  await expect(page.getByTestId('exercises-available')).toContainText('Dumbbell biceps curl')
  await expect(page.getByTestId('exercises-coming-soon')).toHaveCount(0)
  await expect(page.locator('[data-exercise]')).toHaveCount(1)
})
