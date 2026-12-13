import { expect, test } from '@playwright/test'
import { checkpoint, curl, missingPages, VIEWPORTS } from './slice.shared.ts'

// 主線第 1 段（mock）：首頁 → 選彎舉。說明見 slice.shared.ts。

for (const { tag, viewport } of VIEWPORTS) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('主線：首頁 → 選彎舉', async ({ page }, info) => {
      const missing = missingPages(['home'])
      expect(missing, `這條路的畫面不見了：缺 features/{${missing.join(',')}}/route.tsx`).toEqual([])

      // 1. 首頁：動作清單來自 /api/exercises，彎舉可以點
      await page.goto('/')
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
      const available = page.getByTestId('exercises-available')
      const curlLink = available.locator('a[data-exercise="bicep_curl"]')
      await expect(curlLink).toContainText(curl.name.en)
      await checkpoint(page, info, '1-home', tag)

      await curlLink.click()
      await expect(page).toHaveURL(/\/exercise\/bicep_curl$/)
    })
  })
}
