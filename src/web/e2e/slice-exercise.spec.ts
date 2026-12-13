import { expect, test } from '@playwright/test'
import { checkpoint, curl, missingPages, VIEWPORTS } from './slice.shared.ts'

// 主線第 2 段（mock）：動作庫 → 彎舉卡的「上傳」。說明見 slice.shared.ts。
// ROY-765 起舊的動作說明頁 /exercise/:id 併進動作庫（/exercises#id），要領與拍法收在卡片的「細節」裡。

for (const { tag, viewport } of VIEWPORTS) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('主線：動作庫 → 彎舉 → 往上傳', async ({ page }, info) => {
      const missing = missingPages(['exercises', 'exercise'])
      expect(missing, `這條路的畫面不見了：缺 features/{${missing.join(',')}}/route.tsx`).toEqual([])

      // 2. 動作庫（從舊網址進來）：彎舉卡有名稱、小人、常見錯誤；要領與拍法在收合區
      await page.goto('/exercise/bicep_curl')
      await expect(page).toHaveURL(/\/exercises#bicep_curl$/)
      const card = page.locator('article[data-exercise="bicep_curl"]')
      await expect(card.getByRole('heading', { level: 2 })).toHaveText(curl.name.en)
      await expect(card.locator('[data-figure]')).toHaveCount(1)
      await expect(card.getByTestId('exercise-errors').locator('li')).toHaveCount(curl.common_errors.length)
      await card.getByText('Key points and filming tips').click()
      await expect(card.getByTestId('exercise-cues').locator('li')).toHaveCount(curl.cues.length)
      await expect(card).toContainText(curl.camera.tips.en)
      await checkpoint(page, info, '2-exercise', tag)

      // 往上傳：動作帶過去
      await card.getByRole('link', { name: 'Upload' }).click()
      await expect(page).toHaveURL(/\/upload\/bicep_curl$/)
    })
  })
}
