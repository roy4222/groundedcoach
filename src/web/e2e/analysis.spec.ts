/// <reference lib="dom" />
import { rmSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'
import {
  collectErrors,
  makeData,
  mockApi,
  nearestFrame,
  openAnalysis,
  playheadT,
  rep,
  scrubTo,
  seekVideo,
  videoReady,
  videoTime,
} from './analysis.fixtures.ts'

// ROY-676 步驟 1：版面＋影片＋疊圖。兩個尺寸各跑一次；截圖存在 test-results/ 底下（證據用）。
const SIZES = [
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
]
const R_WRIST = 10
const R_ELBOW = 8

type Drawn = Record<string, Record<string, { x: number; y: number }>>

/** 畫布上 (x, y) 附近 5×5 有沒有畫東西。 */
async function inkAt(page: Page, x: number, y: number) {
  return page.getByTestId('overlay').evaluate(
    (c, [x, y]) => {
      const canvas = c as HTMLCanvasElement
      const dpr = Number(canvas.dataset.dpr)
      const d = canvas.getContext('2d')!.getImageData(Math.round(x * dpr) - 2, Math.round(y * dpr) - 2, 5, 5).data
      for (let i = 3; i < d.length; i += 4) if (d[i]! > 0) return true
      return false
    },
    [x, y],
  )
}

/** 整張畫布有幾個不透明的像素。 */
const inkTotal = (page: Page) =>
  page.getByTestId('overlay').evaluate((c) => {
    const canvas = c as HTMLCanvasElement
    const d = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data
    let n = 0
    for (let i = 3; i < d.length; i += 4) if (d[i]! > 0) n++
    return n
  })

async function overlayState(page: Page) {
  const canvas = page.getByTestId('overlay')
  const [x, y, w, h] = (await canvas.getAttribute('data-vp'))!.split(',').map(Number) as [number, number, number, number]
  const drawn = JSON.parse((await canvas.getAttribute('data-drawn')) ?? '{}') as Drawn
  return { vp: { x, y, w, h }, drawn }
}

for (const viewport of SIZES) {
  const tag = `${viewport.width}x${viewport.height}`
  test.describe(`分析畫面 ${tag}`, () => {
    test.use({ viewport })

    test('版面：電腦影片在左、面板在右；手機影片在上、面板在下可捲', async ({ page }, info) => {
      const data = makeData()
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      const stage = (await page.getByTestId('video-stage').boundingBox())!
      const panels = (await page.getByTestId('panels').boundingBox())!
      if (viewport.width >= 900) {
        expect(stage.x + stage.width).toBeLessThanOrEqual(panels.x + 1)
        expect(Math.abs(stage.y - panels.y)).toBeLessThan(40)
      } else {
        expect(stage.y + stage.height).toBeLessThanOrEqual(panels.y + 1)
        expect(stage.height).toBeLessThanOrEqual(viewport.height * 0.45 + 1)
        // 面板往下捲，影片還固定在畫面上方
        await page.mouse.wheel(0, 700)
        await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(300)
        const after = (await page.getByTestId('video-stage').boundingBox())!
        expect(after.y).toBeGreaterThanOrEqual(-1)
        expect(after.y + after.height).toBeLessThanOrEqual(viewport.height * 0.6)
      }
      await page.screenshot({ path: info.outputPath(`layout-${tag}.png`), fullPage: true })
    })

    test('疊圖跟著影片時間動：兩個時間點手腕位置不同、編號標記跟著關節；開關可關掉', async ({ page }, info) => {
      const data = makeData()
      const r2 = data.series.reps.find((r: { rep: number }) => r.rep === 2)
      // 範例的右手肘每一幀都在同一個位置：在 top 前後 0.3 秒把它往右移 0.2，才驗得到「編號跟著關節動」
      for (const f of data.series.frames)
        if (Math.abs(f.t_sec - r2.key_times.top) <= 0.3) f.kp[R_ELBOW][1] += 0.2
      const errors = collectErrors(page)
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      await expect(page.getByTestId('video-stage')).toHaveAttribute('data-source', 'url')

      const wrists: { x: number; y: number }[] = []
      const markers: { x: number; y: number }[] = []
      const elbows: { x: number; y: number }[] = []
      for (const [i, target] of [r2.key_times.bottom, r2.key_times.top].entries()) {
        const t = await seekVideo(page, target)
        await expect.poll(async () => Math.abs((await playheadT(page)) - t)).toBeLessThan(0.1)
        const { vp, drawn } = await overlayState(page)
        const f = nearestFrame(data.series, t)
        // 骨架的右手腕畫在那一幀的位置（容許內插與一幀誤差：8 px）
        const wrist = drawn.skeleton!.right_wrist!
        expect(Math.abs(wrist.x - (vp.x + f.kp[R_WRIST][1] * vp.w))).toBeLessThan(8)
        expect(Math.abs(wrist.y - (vp.y + f.kp[R_WRIST][0] * vp.h))).toBeLessThan(8)
        expect(await inkAt(page, wrist.x, wrist.y)).toBe(true)
        wrists.push(wrist)
        // 編號①標在右手肘旁，跟著關節
        const marker = drawn.markers!['①']!
        expect(Math.abs(marker.x - (vp.x + f.kp[R_ELBOW][1] * vp.w))).toBeLessThan(30)
        expect(Math.abs(marker.y - (vp.y + f.kp[R_ELBOW][0] * vp.h))).toBeLessThan(30)
        expect(await inkAt(page, marker.x, marker.y)).toBe(true)
        markers.push(marker)
        elbows.push({ x: vp.x + f.kp[R_ELBOW][1] * vp.w, y: vp.y + f.kp[R_ELBOW][0] * vp.h })
        await page.screenshot({ path: info.outputPath(`overlay-${tag}-t${i + 1}.png`) })
      }
      expect(Math.hypot(wrists[0]!.x - wrists[1]!.x, wrists[0]!.y - wrists[1]!.y)).toBeGreaterThan(20)
      // 兩個時間點之間，編號①的位移和右手肘的位移一樣
      const elbowMove = { x: elbows[1]!.x - elbows[0]!.x, y: elbows[1]!.y - elbows[0]!.y }
      const markerMove = { x: markers[1]!.x - markers[0]!.x, y: markers[1]!.y - markers[0]!.y }
      expect(Math.hypot(elbowMove.x, elbowMove.y)).toBeGreaterThan(20)
      expect(Math.hypot(markerMove.x - elbowMove.x, markerMove.y - elbowMove.y)).toBeLessThan(8)

      // 播放時畫布有內容、時間往前走
      const t0 = await videoTime(page)
      await page.getByRole('button', { name: /^(play|播放)$/i }).click()
      await expect.poll(() => videoTime(page)).toBeGreaterThan(t0 + 0.3)
      expect(await inkTotal(page)).toBeGreaterThan(50)
      await page.getByRole('button', { name: /^(pause|暫停)$/i }).click()

      // 開關：關掉兩個圖層，畫布全空；打開又有
      await page.getByRole('checkbox', { name: /skeleton|骨架/i }).uncheck()
      await page.getByRole('checkbox', { name: /joint numbers|關節編號/i }).uncheck()
      await expect.poll(() => inkTotal(page)).toBe(0)
      await page.getByRole('checkbox', { name: /skeleton|骨架/i }).check()
      await expect.poll(() => inkTotal(page)).toBeGreaterThan(50)
      expect(errors).toEqual([])
    })

    test('no_video：沒有影片可播，顯示「影片不在這台裝置上」，改用骨架動畫與關鍵幀，不報錯', async ({ page }, info) => {
      const data = makeData()
      const errors = collectErrors(page)
      await mockApi(page, data, { video: false })
      await openAnalysis(page)
      await expect(page.getByTestId('no-video')).toHaveText(/isn.t on this device|影片不在這台裝置上/)
      await expect(page.getByTestId('video-stage')).toHaveAttribute('data-source', 'none')
      await expect(page.getByTestId('video')).toHaveCount(0)
      // 關鍵幀：目前這一下的 3 張
      await scrubTo(page, rep(data, 2).t_start + 0.2)
      await expect(page.getByTestId('keyframes').getByRole('img')).toHaveCount(3)
      // 三張都真的載入（不是只有框）；/stream 的報告走同一條退路（ROY-619 PM 第 3 輪第 2 項，另見 report-stream.spec.ts）
      await expect
        .poll(() => page.getByTestId('keyframes').getByRole('img').evaluateAll((imgs) => imgs.map((i) => (i as HTMLImageElement).naturalWidth > 0)))
        .toEqual([true, true, true])
      expect(await inkTotal(page), '沒按播放也畫出這一刻的骨架').toBeGreaterThan(50)
      // 骨架動畫：按播放，內部時鐘往前走、畫布有內容且會變
      const before = await page.getByTestId('overlay').getAttribute('data-drawn')
      const t0 = await playheadT(page)
      await page.getByRole('button', { name: /^(play|播放)$/i }).click()
      await expect.poll(() => playheadT(page)).toBeGreaterThan(t0 + 0.4)
      expect(await inkTotal(page)).toBeGreaterThan(50)
      expect(await page.getByTestId('overlay').getAttribute('data-drawn')).not.toBe(before)
      await page.screenshot({ path: info.outputPath(`no-video-${tag}.png`) })
      await expect(page.getByRole('alert')).toHaveCount(0)
      expect(errors).toEqual([])
    })
  })
}

test('有影片時正常回放：影片來源是 session 的 video_url，按播放會走', async ({ page }) => {
  const data = makeData()
  await mockApi(page, data, { video: true })
  await openAnalysis(page)
  await videoReady(page)
  await expect(page.getByTestId('no-video')).toHaveCount(0)
  await page.getByRole('button', { name: /^(play|播放)$/i }).click()
  await expect.poll(() => videoTime(page)).toBeGreaterThan(0.5)
  await expect.poll(async () => Math.abs((await playheadT(page)) - (await videoTime(page)))).toBeLessThan(0.1)
})

test('一打開停在第一個計入的下開始的時間（片頭常是全黑的 logo），不是 0 秒；拖曳條仍可拉回 0', async ({ page }, info) => {
  const data = makeData()
  // 第 1 下改成沒計入：要停在第 2 下開始，證明挑的是「計入的」那一下，不是第一下
  for (const r of [...data.session.reps, ...data.series.reps]) if (r.rep === 1) r.counted = false
  Object.assign(rep(data, 1), { reject_reason: 'outside_set', flags: ['outside_set'] })
  data.session.summary.reps_counted -= 1
  data.session.summary.reps_rejected += 1
  const start = rep(data, 2).t_start
  expect(start).toBeGreaterThan(1)
  await mockApi(page, data, { video: true })
  await openAnalysis(page)
  await videoReady(page)
  await expect.poll(async () => Math.abs((await videoTime(page)) - start)).toBeLessThan(0.1)
  await expect.poll(async () => Math.abs((await playheadT(page)) - start)).toBeLessThan(0.1)
  await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', '2')
  await page.screenshot({ path: info.outputPath('start-at-first-counted-rep.png') })
  // 使用者仍可拉回 0
  await scrubTo(page, 0)
  await expect.poll(() => videoTime(page)).toBeLessThan(0.05)
  await expect.poll(() => playheadT(page)).toBeLessThan(0.05)
})

test('沒影片（骨架動畫）也從第一個計入的下開始', async ({ page }) => {
  const data = makeData()
  await mockApi(page, data, { video: false })
  await openAnalysis(page)
  await expect(page.getByTestId('video-stage')).toHaveAttribute('data-source', 'none')
  await expect.poll(async () => Math.abs((await playheadT(page)) - rep(data, 1).t_start)).toBeLessThan(0.01)
})

test('加面板只加檔：多一個假面板檔，畫面多一塊', async ({ page }) => {
  const data = makeData()
  await mockApi(page, data)
  await openAnalysis(page)
  const before = await page.locator('[data-panel]').count()
  expect(before).toBeGreaterThan(0)
  const file = fileURLToPath(new URL('../src/features/report/panels/zz_e2e_dummy.tsx', import.meta.url))
  writeFileSync(
    file,
    "export default { id: 'zz_e2e_dummy', order: 9999, when: () => true, Component: () => <p>e2e dummy panel</p> }\n",
  )
  try {
    await expect(async () => {
      await openAnalysis(page)
      await expect(page.locator('[data-panel="zz_e2e_dummy"]')).toHaveText('e2e dummy panel', { timeout: 2000 })
    }).toPass({ timeout: 20_000 })
    expect(await page.locator('[data-panel]').count()).toBe(before + 1)
  } finally {
    rmSync(file, { force: true })
  }
})
