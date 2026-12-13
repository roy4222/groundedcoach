/// <reference lib="dom" />
import { expect, test, type Page } from '@playwright/test'
import { deg, makeData, mockApi, nearestFrame, openAnalysis, scrubTo, videoReady, videoTime } from './analysis.fixtures.ts'

// ROY-676 步驟 3，ROY-762 改用共用 HUD 曲線：角度曲線＋游標、大角度、游標那一幀的數值（收在細節）。兩個尺寸各跑一次。
const SIZES = [
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
]
const ANGLE = 'elbow_angle_right' // 計次用的角度（frames[].counter_value 跟它一樣）
/** HUD 曲線的 viewBox 寬（components/hud/geometry.ts 的 CURVE_W）。 */
const CURVE_W = 600

const chart = (page: Page) => page.getByTestId('chart')

/** 曲線上游標（播放頭那條直線）的位置換算成秒數。 */
async function cursorT(page: Page) {
  const duration = Number(await chart(page).getAttribute('data-duration'))
  const x = Number(await chart(page).locator('svg line').getAttribute('x1'))
  return (x / CURVE_W) * duration
}

const angleValue = (page: Page, key: string) => page.locator(`[data-panel="frame_values"] [data-angle="${key}"] [data-value]`)

/** 曲線裡有幾段連續的線（看不到的地方斷開）。 */
const segments = (page: Page) =>
  chart(page)
    .locator('svg path[fill="none"]')
    .evaluate((p) => ((p.getAttribute('d') ?? '').match(/M/g) ?? []).length)

async function openDetails(page: Page) {
  await page.getByTestId('details').locator('summary').click()
  await expect(page.locator('[data-panel="frame_values"]')).toBeVisible()
}

for (const viewport of SIZES) {
  const tag = `${viewport.width}x${viewport.height}`
  test.describe(`角度曲線 ${tag}`, () => {
    test.use({ viewport })

    test('拖影片 → 游標與大角度跟著；點曲線 → 影片跳過去；那一幀的數值等於範例檔；標題有秒數', async ({ page }, info) => {
      const data = makeData()
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      await expect(chart(page)).toHaveAttribute('data-angle', ANGLE)
      await openDetails(page)

      for (const target of [3.067, 7.4]) {
        await scrubTo(page, target)
        await expect.poll(async () => Math.abs((await videoTime(page)) - target)).toBeLessThan(0.1)
        const vt = await videoTime(page)
        await expect.poll(async () => Math.abs((await cursorT(page)) - vt)).toBeLessThan(0.1)
        const f = nearestFrame(data.series, vt)
        for (const key of ['elbow_angle_right', 'upper_arm_angle_right', 'trunk_tilt'])
          await expect(angleValue(page, key)).toHaveText(deg(f.angles[key]))
        await expect(page.getByTestId('big-angle')).toHaveAttribute('data-value', String(f.angles[ANGLE]))
        await expect(page.getByTestId('chart-time')).toHaveText(`${vt.toFixed(1)} s / ${data.series.duration_sec.toFixed(1)} s`)
        await page.screenshot({ path: info.outputPath(`chart-${tag}-t${target}.png`), fullPage: true })
      }
      // 有編號的角度先列、順序跟影片上的編號一樣；沒編號的排後面
      await expect(page.locator('[data-panel="frame_values"] [data-angle]')).toHaveText([/①/, /②/, /③/, /—|°/])

      // 點曲線 70% 的位置 → 影片跳到 70% 的時間（用 locator 點：會捲到沒被黏在上方的影片蓋住的位置）
      const svg = chart(page).locator('svg')
      const box = (await svg.boundingBox())!
      await svg.click({ position: { x: box.width * 0.7, y: box.height / 2 } })
      const want = data.series.duration_sec * 0.7
      await expect.poll(async () => Math.abs((await videoTime(page)) - want)).toBeLessThan(0.1)
      await expect.poll(async () => Math.abs((await cursorT(page)) - want)).toBeLessThan(0.1)
    })

    test('那一幀角度是 null（關節看不到）→ 顯示「—」與原因、曲線斷開；有值時連線', async ({ page }) => {
      const base = makeData()
      await mockApi(page, base, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      expect(await segments(page)).toBe(1)

      const data = makeData()
      for (const f of data.series.frames)
        if (f.t_sec >= 5.0 && f.t_sec <= 5.6) {
          f.angles[ANGLE] = null
          f.kp[8][2] = 0.05 // 右手肘信心很低
        }
      await page.unrouteAll()
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      expect(await segments(page)).toBe(2)
      await openDetails(page)
      await scrubTo(page, 5.3)
      await expect.poll(async () => Math.abs((await videoTime(page)) - 5.3)).toBeLessThan(0.1)
      await expect(angleValue(page, ANGLE)).toHaveText('—')
      await expect(page.locator(`[data-panel="frame_values"] [data-angle="${ANGLE}"]`)).toContainText(/not visible|看不到/i)
      await expect(page.getByTestId('big-angle')).toContainText(/not visible|看不到/i)
      await scrubTo(page, 7.4)
      await expect(angleValue(page, ANGLE)).not.toHaveText('—')
    })
  })
}
