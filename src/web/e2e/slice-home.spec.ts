import { expect, test } from '@playwright/test'
import { checkpoint, missingPages, VIEWPORTS } from './slice.shared.ts'

// 主線第 1 段（mock）：總覽 → 上傳影片（先選動作）。說明見 slice.shared.ts。
// ROY-765 起總覽不列動作清單：選動作在上傳頁（/upload）或動作庫（slice-exercise.spec.ts）。

for (const { tag, viewport } of VIEWPORTS) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('主線：總覽 → 上傳影片', async ({ page }, info) => {
      const missing = missingPages(['home'])
      expect(missing, `這條路的畫面不見了：缺 features/{${missing.join(',')}}/route.tsx`).toEqual([])

      // 1. 總覽：大小人、三個大數字、即時／上傳兩顆大按鈕
      await page.goto('/')
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
      await expect(page.getByTestId('hero')).toBeVisible()
      await expect(page.getByTestId('stat-sets')).toBeVisible()
      await expect(page.getByTestId('recent-empty')).toBeVisible() // 新使用者沒有紀錄
      await checkpoint(page, info, '1-home', tag)

      await page.getByRole('link', { name: 'Upload a video' }).click()
      await expect(page).toHaveURL(/\/upload$/)
    })
  })
}
