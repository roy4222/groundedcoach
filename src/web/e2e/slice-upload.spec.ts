import { expect, test } from '@playwright/test'
import { testVideo } from './analysis.fixtures.ts'
import { checkpoint, missingPages, series, SESSION_ID, VIEWPORTS } from './slice.shared.ts'

// 主線第 4 段（mock）：選動作 → 選片 → 勾同意就上傳 → 同一頁看進度 → 跑完自動到分析畫面。說明見 slice.shared.ts。
// ROY-763 起上傳頁自己顯示每一步，不再轉到分析中畫面（/job/:jobId 只留給舊連結，見 slice-job.spec.ts）。

for (const { tag, viewport } of VIEWPORTS) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('主線：選動作 → 選片上傳 → 同一頁看進度 → 分析畫面', async ({ page }, info) => {
      // mock 的工作約 10.5 秒跑完，加上產生影片，給 1 分鐘
      test.setTimeout(60_000)
      const missing = missingPages(['upload'])
      expect(missing, `這條路的畫面不見了：缺 features/{${missing.join(',')}}/route.tsx`).toEqual([])
      const clip = await testVideo(page, series.duration_sec)

      // 4. 先選動作，再選片：還沒同意時，勾了同意才開始
      await page.goto('/upload')
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('Upload a video')
      await page.getByTestId('exercise-picker').locator('[data-exercise="bicep_curl"]').click()
      await expect(page).toHaveURL(/\/upload\/bicep_curl$/)
      await expect(page.getByTestId('exercise')).toHaveAttribute('data-exercise', 'bicep_curl')
      await expect(page.getByTestId('consent-notice').locator('li')).not.toHaveCount(0)
      await page.locator('input[type=file]').setInputFiles(clip)
      await expect(page.getByTestId('picked')).toContainText(/ · \d+(\.\d)? s/)
      await checkpoint(page, info, '4-upload', tag)
      await page.getByRole('checkbox').check()

      // 同一頁看每一步，跑完自動轉到分析畫面
      await expect(page.getByTestId('upload-steps').locator(':scope > li')).not.toHaveCount(0)
      await checkpoint(page, info, '4-upload-progress', tag)
      await expect(page).toHaveURL(new RegExp(`/report/${SESSION_ID}$`), { timeout: 30_000 })
    })
  })
}
