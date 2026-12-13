import { expect, test } from '@playwright/test'
import { checkpoint, curl, missingPages, VIEWPORTS } from './slice.shared.ts'

// 主線第 2、3 段（mock）：動作說明 → 擺手機 → 點「上傳影片」。說明見 slice.shared.ts。

for (const { tag, viewport } of VIEWPORTS) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('主線：動作說明 → 擺手機 → 往上傳', async ({ page }, info) => {
      const missing = missingPages(['exercise'])
      expect(missing, `這條路的畫面不見了：缺 features/{${missing.join(',')}}/route.tsx`).toEqual([])

      // 2. 動作說明：名稱、要領（跟目錄一樣多條）、常見錯誤、3D 預覽位
      await page.goto('/exercise/bicep_curl')
      await expect(page.getByRole('heading', { level: 1 })).toHaveText(curl.name.en)
      await expect(page.getByTestId('cues').locator('li')).toHaveCount(curl.cues.length)
      await expect(page.getByTestId('cues')).toContainText(curl.cues[0].en)
      await expect(page.getByTestId('common-errors').locator('li')).toHaveCount(curl.common_errors.length)
      const preview = page.getByTestId('preview-slot')
      await expect(preview).toBeVisible()
      // D9a3 的 3D 元件合併前是占位框；有元件時才斷言畫布
      await expect(preview.locator('canvas, [data-testid=preview-placeholder]').first()).toBeVisible()
      if ((await preview.getByTestId('preview-placeholder').count()) === 0) await expect(preview.locator('canvas')).toBeVisible()
      await checkpoint(page, info, '2-exercise', tag)

      // 3. 擺手機（動作說明頁的「Set up your phone」段）：拍攝角度、要入鏡的部位、提示
      const camera = page.getByRole('heading', { name: 'Set up your phone' })
      await camera.scrollIntoViewIfNeeded()
      await expect(camera).toBeVisible()
      await expect(page.getByTestId('camera-views')).toBeVisible()
      await expect(page.getByTestId('camera-parts')).toBeVisible()
      await expect(page.getByTestId('camera-tips')).toHaveText(curl.camera.tips.en)
      await checkpoint(page, info, '3-setup-camera', tag, page.getByRole('region', { name: 'Set up your phone' }))

      // 往上傳：動作帶過去
      await page.getByRole('link', { name: 'Upload a video' }).click()
      await expect(page).toHaveURL(/\/upload\?exercise=bicep_curl$/)
    })
  })
}
