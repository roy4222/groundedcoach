/// <reference lib="dom" />
import { expect, test, type Page } from '@playwright/test'
import { deg, makeData, mockApi, nearestFrame, openAnalysis, scrubTo, videoReady, videoTime } from './analysis.fixtures.ts'

// ROY-676 步驟 3：角度曲線＋游標＋游標那一幀的數值。兩個尺寸各跑一次。
const SIZES = [
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
]
const ANGLE = 'elbow_angle_right' // 計次用的角度（frames[].counter_value 跟它一樣）

/** 曲線上游標的位置換算成秒數。 */
async function cursorT(page: Page) {
  const svg = page.getByTestId('chart-svg')
  const [x0, x1, duration] = await Promise.all(['data-x0', 'data-x1', 'data-duration'].map(async (a) => Number(await svg.getAttribute(a))))
  const x = Number(await page.getByTestId('chart-cursor').getAttribute('x1'))
  return ((x - x0!) / (x1! - x0!)) * duration!
}

const angleValue = (page: Page, key: string) => page.locator(`[data-panel="frame_values"] [data-angle="${key}"] [data-value]`)

/** 曲線（已播放＋未播放）裡有幾段連續的線。 */
const segments = (page: Page) =>
  page.getByTestId('chart-line').evaluate((p) => ((p.getAttribute('d') ?? '').match(/M/g) ?? []).length)

for (const viewport of SIZES) {
  const tag = `${viewport.width}x${viewport.height}`
  test.describe(`角度曲線 ${tag}`, () => {
    test.use({ viewport })

    test('拖影片 → 游標跟著；點曲線 → 影片跳過去；那一幀的數值等於範例檔；標題有秒數', async ({ page }, info) => {
      const data = makeData()
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      await expect(page.getByTestId('chart-angle')).toHaveValue(ANGLE)

      for (const target of [3.067, 7.4]) {
        await scrubTo(page, target)
        await expect.poll(async () => Math.abs((await videoTime(page)) - target)).toBeLessThan(0.1)
        const vt = await videoTime(page)
        await expect.poll(async () => Math.abs((await cursorT(page)) - vt)).toBeLessThan(0.1)
        const f = nearestFrame(data.series, vt)
        for (const key of ['elbow_angle_right', 'upper_arm_angle_right', 'trunk_tilt'])
          await expect(angleValue(page, key)).toHaveText(deg(f.angles[key]))
        await expect(page.getByTestId('chart-time')).toHaveText(`${vt.toFixed(1)} s / ${data.series.duration_sec.toFixed(1)} s`)
        await page.screenshot({ path: info.outputPath(`chart-${tag}-t${target}.png`), fullPage: true })
      }
      // 有編號的角度先列、順序跟影片上的編號一樣；沒編號的排後面
      await expect(page.locator('[data-panel="frame_values"] [data-angle]')).toHaveText([/①/, /②/, /③/, /elbow_angle_left|—/])

      // 點曲線 70% 的位置 → 影片跳到 70% 的時間
      // 用 locator 點：會捲到看得到、且沒被固定在上方的影片蓋住的位置
      const plot = page.getByTestId('chart-plot')
      const box = (await plot.boundingBox())!
      await plot.click({ position: { x: box.width * 0.7, y: box.height / 2 } })
      const want = data.series.duration_sec * 0.7
      await expect.poll(async () => Math.abs((await videoTime(page)) - want)).toBeLessThan(0.1)
      await expect.poll(async () => Math.abs((await cursorT(page)) - want)).toBeLessThan(0.1)

      // 可切別的角度
      await page.getByTestId('chart-angle').selectOption('trunk_tilt')
      await expect(page.getByTestId('chart-title')).toContainText(/torso lean/i)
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
      await scrubTo(page, 5.3)
      await expect.poll(async () => Math.abs((await videoTime(page)) - 5.3)).toBeLessThan(0.1)
      await expect(angleValue(page, ANGLE)).toHaveText('—')
      await expect(page.locator(`[data-panel="frame_values"] [data-angle="${ANGLE}"]`)).toContainText(/not visible|看不到/i)
      await scrubTo(page, 7.4)
      await expect(angleValue(page, ANGLE)).not.toHaveText('—')
    })
  })
}
