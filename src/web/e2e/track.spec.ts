/// <reference lib="dom" />
import { expect, test, type Page } from '@playwright/test'
import { collectErrors, makeData, mockApi, openAnalysis, playheadT, seekVideo, videoReady } from './analysis.fixtures.ts'

// ROY-645 步驟 3：手腕軌跡圖層＋「軌跡」面板（mock）。截圖存在 test-results/ 底下（證據用）。
test.use({ viewport: { width: 1280, height: 800 } })
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
})

type Pt = { x: number; y: number }
type TrackPoint = { t_sec: number; x: number; y: number }

const drawnPath = async (page: Page) => {
  const canvas = page.getByTestId('overlay')
  const drawn = JSON.parse((await canvas.getAttribute('data-drawn')) ?? '{}') as Record<string, Record<string, Pt>>
  const [x, y, w, h] = (await canvas.getAttribute('data-vp'))!.split(',').map(Number) as [number, number, number, number]
  return { path: drawn.wrist_path, vp: { x, y, w, h } }
}

/** 畫布上 (x, y) 附近 size×size 的像素：有沒有黃色（已播放）、有沒有任何東西。 */
const pixelsAt = (page: Page, p: Pt, size: number) =>
  page.getByTestId('overlay').evaluate(
    (c, [x, y, size]) => {
      const canvas = c as HTMLCanvasElement
      const dpr = Number(canvas.dataset.dpr)
      const half = Math.floor((size * dpr) / 2)
      const d = canvas.getContext('2d')!.getImageData(Math.round(x * dpr) - half, Math.round(y * dpr) - half, 2 * half + 1, 2 * half + 1).data
      let yellow = 0
      let ink = 0
      for (let i = 0; i < d.length; i += 4) {
        if (d[i + 3]! === 0) continue
        ink++
        if (d[i]! > 200 && d[i + 1]! > 160 && d[i + 2]! < 90 && d[i + 3]! > 200) yellow++
      }
      return { yellow, ink }
    },
    [p.x, p.y, size] as const,
  )

const toggle = (page: Page, name: string) => page.getByRole('checkbox', { name })

async function seekTo(page: Page, target: number) {
  const t = await seekVideo(page, target)
  await expect.poll(async () => Math.abs((await playheadT(page)) - t)).toBeLessThan(0.05)
  return t
}

/** 軌跡在時間 t 的位置（兩點之間內插），換成畫布 px。 */
function trackAt(points: TrackPoint[], t: number, vp: { x: number; y: number; w: number; h: number }): Pt {
  const i = points.findIndex((p) => p.t_sec > t)
  const a = points[i - 1]!
  const b = points[i]!
  const w = (t - a.t_sec) / (b.t_sec - a.t_sec)
  return { x: vp.x + (a.x + (b.x - a.x) * w) * vp.w, y: vp.y + (a.y + (b.y - a.y) * w) * vp.h }
}

const sec = (v: number | null) => (v === null ? '—' : `${Number(v.toFixed(2))} s`)

test('打開「手腕軌跡」後影片上有軌跡線，已播放的部分上色；面板列出每下上升與下放秒數，數字等於範例', async ({ page }, info) => {
  const data = makeData()
  const errors = collectErrors(page)
  await mockApi(page, data, { video: true })
  await openAnalysis(page)
  await videoReady(page)
  const points: TrackPoint[] = data.series.track.points
  const r1 = data.series.reps.find((r: { rep: number }) => r.rep === 1)
  const ascent = r1.phases.find((p: { name: string }) => p.name === 'ascent')
  const top = r1.phases.find((p: { name: string }) => p.name === 'top')

  // 預設關；只留軌跡（關掉骨架與編號），像素才看得出是軌跡畫的
  await expect(toggle(page, '手腕軌跡')).not.toBeChecked()
  await toggle(page, '骨架').uncheck()
  await toggle(page, '關節編號').uncheck()
  await toggle(page, '手腕軌跡').check()

  // 上升到一半：上升的前半段已播放（黃），頂點還沒播（不是黃）
  const t = await seekTo(page, (ascent.t_start + ascent.t_end) / 2)
  await expect.poll(async () => (await drawnPath(page)).path?.now).toBeTruthy()
  const { path, vp } = await drawnPath(page)
  const want = trackAt(points, t, vp)
  console.log(`t=${t.toFixed(3)} 軌跡現在位置 (${path!.now!.x.toFixed(1)}, ${path!.now!.y.toFixed(1)})，範例內插 (${want.x.toFixed(1)}, ${want.y.toFixed(1)})`)
  expect(Math.hypot(path!.now!.x - want.x, path!.now!.y - want.y)).toBeLessThan(2)
  const playedPt = trackAt(points, (ascent.t_start + t) / 2, vp)
  const topPt = trackAt(points, (top.t_start + top.t_end) / 2, vp)
  const played = await pixelsAt(page, playedPt, 5)
  const unplayed = await pixelsAt(page, topPt, 13)
  console.log(`已播放那一點：黃 ${played.yellow}／有畫 ${played.ink}；還沒播的頂點：黃 ${unplayed.yellow}／有畫 ${unplayed.ink}`)
  expect(played.yellow).toBeGreaterThan(0)
  expect(unplayed.ink).toBeGreaterThan(0)
  expect(unplayed.yellow).toBe(0)
  await page.screenshot({ path: info.outputPath('track-available.png'), fullPage: true })

  // 播到下放：頂點也上色了
  await seekTo(page, r1.phases.find((p: { name: string }) => p.name === 'descent').t_start + 0.3)
  await expect.poll(async () => (await pixelsAt(page, topPt, 5)).yellow).toBeGreaterThan(0)

  // 面板：每下上升、下放秒數等於範例（null 顯示「—」），這一下標亮
  const panel = page.getByTestId('track-panel')
  await expect(panel).toHaveAttribute('data-available', 'true')
  await expect(panel.getByRole('heading')).toHaveText('手腕軌跡')
  const rows = data.series.track.rep_times as { rep: number; ascent_sec: number | null; descent_sec: number | null }[]
  await expect(panel.locator('tbody tr')).toHaveCount(rows.length)
  for (const r of rows) {
    const row = panel.locator(`tr[data-rep="${r.rep}"]`)
    await expect(row.locator('[data-ascent]')).toHaveText(sec(r.ascent_sec))
    await expect(row.locator('[data-descent]')).toHaveText(sec(r.descent_sec))
  }
  console.log(`面板：${rows.map((r) => `#${r.rep} ${sec(r.ascent_sec)}/${sec(r.descent_sec)}`).join('、')}`)
  await expect(panel.locator('tr[aria-current="true"]')).toHaveAttribute('data-rep', '1')

  // 開關關掉：軌跡不見
  await toggle(page, '手腕軌跡').uncheck()
  await expect.poll(async () => (await drawnPath(page)).path).toBeUndefined()
  expect(errors).toEqual([])
})

test('先紅後綠：track.available 是 false 時顯示「未提供」與原因，不顯示錯誤；有資料時顯示軌跡', async ({ page }, info) => {
  const data = makeData()
  data.series.track = { available: false, source: 'wrist', points: [], rep_times: [], unavailable_reason: 'not_implemented' }
  const errors = collectErrors(page)
  await mockApi(page, data, { video: true })
  await openAnalysis(page)
  await videoReady(page)
  await toggle(page, '手腕軌跡').check()
  await seekTo(page, 2)

  const panel = page.getByTestId('track-panel')
  await expect(panel).toHaveAttribute('data-available', 'false')
  await expect(page.getByTestId('track-unavailable')).toHaveText('未提供')
  await expect(page.getByTestId('track-reason')).toHaveText('原因：分析還沒有產生軌跡。')
  await expect(panel.locator('table')).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect((await drawnPath(page)).path).toEqual({})
  await page.screenshot({ path: info.outputPath('track-unavailable.png'), fullPage: true })

  // 有資料時（同一個畫面重新載入、改回範例）：照常有軌跡與秒數
  await mockApi(page, makeData(), { video: true })
  await page.reload()
  await videoReady(page)
  await toggle(page, '手腕軌跡').check()
  await seekTo(page, 2)
  await expect(page.getByTestId('track-panel')).toHaveAttribute('data-available', 'true')
  await expect.poll(async () => (await drawnPath(page)).path?.now).toBeTruthy()
  expect(errors).toEqual([])
})
