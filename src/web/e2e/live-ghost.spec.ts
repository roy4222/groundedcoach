/// <reference lib="dom" />
import os from 'node:os'
import { expect, test, type Page } from '@playwright/test'

// D8d5 步驟 2：即時畫面的標準姿勢疊圖。Chromium 假相機＋假傳輸（重播 C1f 的 bicep_curl_10reps：
// keypoints 在 1.5 秒〔seq 3〕與 17.7 秒〔seq 13，右手腕位置不同〕）。疊圖的 canvas 用 data-draws、data-seq 報畫了幾次、畫哪一則。
test.use({ launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] } })

async function openLive(page: Page) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  await page.goto('/live')
  await page.getByRole('button', { name: /^(start|開始)$/i }).click()
  return errors
}

const canvas = (page: Page) => page.locator('[data-gc-overlay="ghost"] canvas')
const draws = async (page: Page) => Number((await canvas(page).getAttribute('data-draws')) ?? 0)

test('沒有 keypoints 事件時不畫、不報錯；有事件時畫出來', async ({ page }) => {
  const errors = await openLive(page)
  await page.waitForTimeout(800) // 第一則 keypoints 在 1.5 秒
  await expect(canvas(page)).not.toHaveAttribute('data-draws')
  await expect(canvas(page)).toHaveAttribute('data-seq', '3', { timeout: 5000 })
  await expect(canvas(page)).toHaveAttribute('data-aligned', 'true')
  expect(await draws(page)).toBeGreaterThan(0)
  expect(errors).toEqual([])
})

test('疊圖跟著事件更新；畫面有「示意」；開關可關', async ({ page }) => {
  test.setTimeout(60_000)
  await openLive(page)
  await expect(page.getByText('Illustration only — not used for judging')).toBeVisible()
  await expect(canvas(page)).toHaveAttribute('data-seq', '3', { timeout: 5000 })
  await page.screenshot({ path: test.info().outputPath('ghost-seq3.png') })
  await expect(canvas(page)).toHaveAttribute('data-seq', '13', { timeout: 25_000 })
  await page.screenshot({ path: test.info().outputPath('ghost-seq13.png') })

  await page.getByRole('button', { name: 'Standard pose: on' }).click()
  await expect(page.getByRole('button', { name: 'Standard pose: off' })).toHaveAttribute('aria-pressed', 'false')
  await expect(page.getByText('Illustration only — not used for judging')).toBeHidden()
  const frozen = await draws(page)
  await page.waitForTimeout(500)
  expect(await draws(page)).toBe(frozen) // 關了就不再畫
  const blank = await canvas(page).evaluate((c: HTMLCanvasElement) =>
    c.getContext('2d')!.getImageData(0, 0, c.width, c.height).data.every((v) => v === 0),
  )
  expect(blank).toBe(true)
  await page.screenshot({ path: test.info().outputPath('ghost-off.png') })
})

test('4 倍 CPU 節流下，畫布每秒更新不低於 15 次', async ({ page }) => {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
  await openLive(page)
  await expect(canvas(page)).toHaveAttribute('data-seq', '3', { timeout: 10_000 })
  const before = await draws(page)
  const seconds = 3
  await page.waitForTimeout(seconds * 1000)
  const perSec = ((await draws(page)) - before) / seconds
  const gl = await page.evaluate(() => {
    const gl = document.createElement('canvas').getContext('webgl')
    const ext = gl?.getExtension('WEBGL_debug_renderer_info')
    return ext ? String(gl!.getParameter(ext.UNMASKED_RENDERER_WEBGL)) : 'unknown'
  })
  console.log(
    `ghost canvas updates/sec (4x CPU throttle): ${perSec.toFixed(1)} | machine: ${os.cpus()[0]?.model} x${os.cpus().length}, ${os.platform()} ${os.release()} | renderer: ${gl}`,
  )
  expect(perSec).toBeGreaterThanOrEqual(15)
})
