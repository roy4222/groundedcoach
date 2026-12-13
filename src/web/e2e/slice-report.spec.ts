import { expect, test } from '@playwright/test'
import { testVideo } from './analysis.fixtures.ts'
import { checkpoint, missingPages, serveVideo, series, SESSION_ID, VIEWPORTS } from './slice.shared.ts'

// 主線第 6 段（mock）：分析畫面。說明見 slice.shared.ts。

for (const { tag, viewport } of VIEWPORTS) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('主線：分析畫面', async ({ page }, info) => {
      const missing = missingPages(['report'])
      expect(missing, `這條路的畫面不見了：缺 features/{${missing.join(',')}}/route.tsx`).toEqual([])
      const clip = await testVideo(page, series.duration_sec)
      await serveVideo(page, clip)

      // 6. 分析畫面：影片讀得到、各面板都在
      await page.goto(`/report/${SESSION_ID}`)
      await expect(page.getByTestId('analysis')).toBeVisible()
      const video = page.getByTestId('video')
      await expect(video).toBeVisible()
      await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThanOrEqual(1)
      const panels = page.getByTestId('panels')
      for (const id of ['header', 'phase', 'rep_chips', 'rep_numbers', 'frame_values', 'checklist', 'advice', 'not_visible'])
        await expect(panels.locator(`[data-panel="${id}"]`), `分析畫面少了 ${id} 面板`).toBeVisible()
      // 角度曲線（D8a8 步驟 3）存在才斷言
      if ((await panels.locator('[data-panel="angle_chart"]').count()) > 0) await expect(page.getByTestId('chart-line')).toBeVisible()
      await expect(page.getByTestId('checklist').locator('[data-check-id]').first()).toBeVisible()
      await expect(page.getByTestId('advice')).toBeVisible()
      await checkpoint(page, info, '6-analysis', tag)
    })
  })
}
