import { expect, test } from '@playwright/test'
import { testVideo } from './analysis.fixtures.ts'
import { checkpoint, missingPages, series, VIEWPORTS } from './slice.shared.ts'

// 主線第 4 段（mock）：選片上傳 → 轉到分析中。說明見 slice.shared.ts。

for (const { tag, viewport } of VIEWPORTS) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('主線：選片上傳 → 分析中', async ({ page }, info) => {
      const missing = missingPages(['upload'])
      expect(missing, `這條路的畫面不見了：缺 features/{${missing.join(',')}}/route.tsx`).toEqual([])
      const clip = await testVideo(page, series.duration_sec)

      // 4. 選片上傳：動作帶過來、選檔、勾同意、進度到 100%
      await page.goto('/upload?exercise=bicep_curl')
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('Upload a set')
      await expect(page.getByTestId('exercise')).toContainText('bicep_curl')
      await expect(page.getByTestId('consent-notice').locator('li')).not.toHaveCount(0)
      await page.locator('input[type=file]').setInputFiles(clip)
      await expect(page.getByTestId('picked')).toContainText(/ · \d+(\.\d)? s/)
      await page.getByRole('checkbox').check()
      await checkpoint(page, info, '4-upload', tag)
      await page.getByRole('button', { name: 'Upload and analyze' }).click()

      await expect(page).toHaveURL(/\/job\/mock-[0-9a-z]+$/)
    })
  })
}
