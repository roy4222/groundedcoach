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
      // 總結頁版面（ROY-782）：分數＋總結 → 做得好／要改 → 每一下；其他（AI 原句與查核、每下小卡、檢查、MCP、角度與曲線、數字、模型與耗時）收在「進階」
      const panels = page.getByTestId('panels')
      for (const id of ['header', 'points', 'rep_list'])
        await expect(panels.locator(`[data-panel="${id}"]`), `分析畫面少了 ${id} 面板`).toBeVisible()
      await expect(page.getByTestId('summary')).toBeVisible()
      await page.getByTestId('details').locator('summary').click()
      await expect(page.getByTestId('coach').locator('li').first()).toBeVisible()
      for (const id of ['pass_rate', 'coach', 'rep_chips', 'phase', 'angle_chart', 'rep_numbers', 'frame_values', 'checklist', 'not_visible', 'models', 'mcp'])
        await expect(panels.locator(`[data-panel="${id}"]`), `進階裡少了 ${id} 面板`).toBeVisible()
      // mock 的 GET /api/jobs/{job_id}/mcp：7 個 namespace 都列（ROY-762）
      await expect(page.getByTestId('mcp').locator('[data-mcp-ns]')).toHaveCount(7)
      await expect(page.getByTestId('checklist').locator('[data-check-id]').first()).toBeVisible()
      await checkpoint(page, info, '6-analysis', tag)
    })
  })
}
