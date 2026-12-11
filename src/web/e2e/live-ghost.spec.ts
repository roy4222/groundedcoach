/// <reference lib="dom" />
// ↑ page.evaluate／addInitScript 裡的程式跑在瀏覽器：要 DOM 型別（tsconfig.node.json 只有 ES2023）。
import os from 'node:os'
import { expect, test, type Page } from '@playwright/test'

// D8d5 步驟 2：即時畫面的標準姿勢疊圖。D8d1 的即時頁＋Chromium 假相機＋假傳輸重播 fixtures/ghost_keypoints.json：
// keypoints 每秒 10 則，在 1.5–5.0 秒與 6.5–9.5 秒（中間 1.5 秒沒有）；兩手彎舉，一下 3 秒。
// 疊圖的 canvas 用 data-draws（畫了幾次）、data-kp（畫的是第幾則 keypoints）、data-wrist（本人右手腕畫在哪）報給測試。
test.use({
  permissions: ['camera'],
  launchOptions: { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] },
})


async function openLive(page: Page) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('en')))
  await page.goto('/live?fixture=ghost_keypoints&speed=1')
  await page.getByRole('button', { name: 'Start' }).click()
  return errors
}

const canvas = (page: Page) => page.locator('[data-gc-overlay="ghost"] canvas')
const attr = async (page: Page, name: string) => (await canvas(page).getAttribute(`data-${name}`)) ?? ''
const draws = async (page: Page) => Number(await attr(page, 'draws'))
const blank = (page: Page) =>
  canvas(page).evaluate((c: HTMLCanvasElement) =>
    c.getContext('2d')!.getImageData(0, 0, c.width, c.height).data.every((v) => v === 0),
  )

test('沒有 keypoints 事件時不畫、不報錯；有事件時畫出來', async ({ page }) => {
  const errors = await openLive(page)
  await expect(page.getByTestId('live-state')).toHaveAttribute('data-state', 'live') // hello 在 0.3 秒
  await expect(canvas(page)).not.toHaveAttribute('data-draws') // 第一則 keypoints 在 1.5 秒
  expect(await blank(page)).toBe(true)
  await expect(canvas(page)).toHaveAttribute('data-kp', /\d+/, { timeout: 5000 })
  await expect(canvas(page)).toHaveAttribute('data-aligned', 'true')
  expect(await draws(page)).toBeGreaterThan(0)
  expect(await blank(page)).toBe(false)
  expect(errors).toEqual([])
})

test('疊圖跟著事件更新；超過 1 秒沒有 keypoints 就清掉；畫面有「示意」；開關可關', async ({ page }, testInfo) => {
  test.setTimeout(40_000)
  await openLive(page)
  const note = page.getByTestId('ghost-note')
  await expect(note).toBeVisible()
  await expect(note).toContainText('Illustration only')
  await expect(note).toHaveAttribute('title', 'Illustration only, not used to judge your form.')

  // 跟著事件更新：畫的那一則往前走，手腕位置跟著變
  await expect(canvas(page)).toHaveAttribute('data-kp', /\d+/, { timeout: 5000 })
  const a = { kp: Number(await attr(page, 'kp')), wrist: await attr(page, 'wrist') }
  await page.screenshot({ path: testInfo.outputPath('ghost-a.png') })
  await page.waitForTimeout(1200)
  const b = { kp: Number(await attr(page, 'kp')), wrist: await attr(page, 'wrist') }
  await page.screenshot({ path: testInfo.outputPath('ghost-b.png') })
  expect(b.kp).toBeGreaterThan(a.kp + 5)
  expect(b.wrist).not.toBe(a.wrist)
  testInfo.annotations.push({ type: 'wrist', description: `kp ${a.kp} → ${a.wrist}; kp ${b.kp} → ${b.wrist}` })

  // 5.0–6.5 秒沒有 keypoints：過 1 秒就清掉、不再畫；6.5 秒後又畫
  await expect.poll(() => blank(page), { timeout: 8000 }).toBe(true)
  const paused = await draws(page)
  await page.waitForTimeout(200)
  expect(await draws(page)).toBe(paused)
  await page.screenshot({ path: testInfo.outputPath('ghost-stale.png') })
  await expect.poll(() => draws(page), { timeout: 5000 }).toBeGreaterThan(paused)
  expect(await blank(page)).toBe(false)

  // 開關可關：說明拿掉、不再畫、畫布清空
  const toggle = page.getByRole('button', { name: 'Standard pose', exact: true })
  await expect(toggle).toHaveAttribute('aria-pressed', 'true')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-pressed', 'false')
  await expect(note).toBeHidden()
  const frozen = await draws(page)
  await page.waitForTimeout(500)
  expect(await draws(page)).toBe(frozen)
  expect(await blank(page)).toBe(true)
  await page.screenshot({ path: testInfo.outputPath('ghost-off.png') })
})

test('4 倍 CPU 節流下，畫布每秒更新不低於 15 次', async ({ page }) => {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
  await openLive(page)
  await expect(canvas(page)).toHaveAttribute('data-kp', /\d+/, { timeout: 10_000 })
  const before = await draws(page)
  const seconds = 2 // 第一段 keypoints 在 1.5–5.0 秒，量在這段裡面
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
