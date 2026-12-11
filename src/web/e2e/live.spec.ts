/// <reference lib="dom" />
// ↑ page.evaluate／addInitScript 裡的程式跑在瀏覽器：要 DOM 型別（tsconfig.node.json 只有 ES2023）。
import { expect, test, type Page } from '@playwright/test'

// 即時頁骨架：Chromium 假相機＋假傳輸（mock 模式自動用 fixture，照時間重播範例事件，不連網路）。
test.use({
  permissions: ['camera'],
  launchOptions: { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] },
})

type Recorded = { gum: MediaStreamConstraints[]; states: string[] }

/** 開頁前裝好：攔截 getUserMedia 記下條件；記下狀態列出現過的每個字（「連線中」只出現一下子）。 */
async function record(page: Page, opts: { denyCamera?: boolean } = {}) {
  await page.addInitScript((deny) => {
    const rec = { gum: [] as MediaStreamConstraints[], states: [] as string[] }
    ;(window as unknown as { __live: typeof rec }).__live = rec
    const md = navigator.mediaDevices
    const original = md.getUserMedia.bind(md)
    md.getUserMedia = (constraints?: MediaStreamConstraints) => {
      rec.gum.push(JSON.parse(JSON.stringify(constraints ?? {})))
      if (deny) return Promise.reject(new DOMException('denied', 'NotAllowedError'))
      return original(constraints)
    }
    new MutationObserver(() => {
      const text = document.querySelector('[data-testid="live-state"]')?.textContent
      if (text && rec.states.at(-1) !== text) rec.states.push(text)
    }).observe(document, { subtree: true, childList: true, characterData: true })
  }, opts.denyCamera ?? false)
}

const recorded = (page: Page) => page.evaluate(() => (window as unknown as { __live: Recorded }).__live)

test('開相機（不收音）→ 連線中 → 已連線 → 收到 set_end 顯示結束', async ({ page }, testInfo) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await record(page)

  await page.goto('/live?exercise=bicep_curl&fixture=ten_reps&speed=2')
  const state = page.getByTestId('live-state')
  await expect(state).toHaveText('Ready')
  await page.getByRole('button', { name: 'Start' }).click()

  // 相機真的開了：<video> 拿到假相機的影像
  const video = page.getByTestId('live-video')
  await expect
    .poll(() => video.evaluate((v: HTMLVideoElement) => (v.srcObject as MediaStream | null)?.getVideoTracks()[0]?.readyState))
    .toBe('live')
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.videoWidth)).toBeGreaterThan(0)

  await expect(state).toHaveText('Connected')
  await expect(state).toHaveAttribute('data-state', 'live')
  await page.screenshot({ path: testInfo.outputPath('live-connected.png') })

  await expect(state).toHaveText('Set finished', { timeout: 15_000 })
  await expect(state).toHaveAttribute('data-state', 'ended')
  await expect(page.getByRole('link', { name: 'See the report' })).toHaveAttribute('href', '/report/sess_live_demo_0001')
  await expect(page.getByRole('button', { name: 'Start next set' })).toBeVisible()
  // 一組結束就關相機
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => (v.srcObject as MediaStream | null)?.active ?? false)).toBe(false)
  await page.screenshot({ path: testInfo.outputPath('live-ended.png') })

  const rec = await recorded(page)
  expect(rec.states).toEqual(['Ready', 'Connecting…', 'Connected', 'Set finished'])
  // 不收音守門：每次開相機都明講 audio: false
  expect(rec.gum.length).toBeGreaterThan(0)
  for (const c of rec.gum) expect(c.audio).toBe(false)
  expect(errors).toEqual([])
})

test('相機被擋：顯示說明與「改用影片上傳」，不當掉', async ({ page }) => {
  await record(page, { denyCamera: true })
  await page.goto('/live')
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByRole('alert')).toContainText('The camera is blocked')
  await expect(page.getByRole('link', { name: 'Upload a video instead' })).toHaveAttribute('href', '/upload')
  await expect(page.getByTestId('live-state')).toHaveText('Ready')
})

test('按停止：狀態變成已停止', async ({ page }) => {
  await record(page)
  await page.goto('/live?speed=0.5')
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByTestId('live-state')).toHaveText('Connected')
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByTestId('live-state')).toHaveText('Stopped')
  await expect(page.getByTestId('live-state')).toHaveAttribute('data-state', 'ended')
})
