import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { testVideo } from './analysis.fixtures.ts'
import { checkpoint, job, missingPages, series, SESSION_ID, VIEWPORTS } from './slice.shared.ts'

// 主線第 5 段（mock）：分析中 → 跑完自動轉到分析畫面。說明見 slice.shared.ts。
// 工作直接打 mock 的上傳端點建（跟上傳頁送的欄位一樣），不經過上傳頁。

for (const { tag, viewport } of VIEWPORTS) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('主線：分析中 → 分析畫面', async ({ page }, info) => {
      // mock 的工作約 10.5 秒跑完，加上產生影片，給 1 分鐘
      test.setTimeout(60_000)
      const missing = missingPages(['job'])
      expect(missing, `這條路的畫面不見了：缺 features/{${missing.join(',')}}/route.tsx`).toEqual([])
      const clip = await testVideo(page, series.duration_sec)
      const res = await page.request.post('/api/jobs', {
        multipart: {
          video: { name: 'slice.webm', mimeType: 'video/webm', buffer: readFileSync(clip) },
          exercise: 'bicep_curl',
          user_id: 'e2e_user',
        },
      })
      expect(res.status()).toBe(202)
      const { job_id: jobId } = (await res.json()) as { job_id: string }

      // 5. 分析中：網址帶 job_id、步驟清單照 job 的站數、看得到進行中
      await page.goto(`/job/${jobId}`)
      await expect(page).toHaveURL(/\/job\/mock-[0-9a-z]+$/)
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('Analyzing your set')
      const log = page.getByTestId('progress-log')
      await expect(log.locator(':scope > li')).toHaveCount(job.stages.length)
      // mock 的工作約 10.5 秒跑完就自動轉頁：狀態也接受 done，掃字和截圖緊接著做
      await expect(page.getByTestId('job-state')).toHaveAttribute('data-state', /^(queued|running|done)$/)
      await checkpoint(page, info, '5-job', tag)

      // 6. 跑完自動轉到分析畫面
      await expect(page).toHaveURL(new RegExp(`/report/${SESSION_ID}$`), { timeout: 30_000 })
    })
  })
}
