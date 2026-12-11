/// <reference lib="dom" />
import { expect, test, type Page } from '@playwright/test'
import { collectErrors, makeData, mockApi, openAnalysis, playheadT, seekVideo, videoReady } from './analysis.fixtures.ts'

// ROY-645 步驟 2：分析畫面疊標準姿勢（mock）。截圖存在 test-results/ 底下（證據用）。
test.use({ viewport: { width: 1280, height: 800 } })
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
})

type Pt = { x: number; y: number }
type Drawn = Record<string, Record<string, Pt>>

const drawn = async (page: Page) =>
  JSON.parse((await page.getByTestId('overlay').getAttribute('data-drawn')) ?? '{}') as Drawn
const ghostOf = async (page: Page) => (await drawn(page)).ghost

/** 整張畫布有幾個不透明的像素。 */
const inkTotal = (page: Page) =>
  page.getByTestId('overlay').evaluate((c) => {
    const canvas = c as HTMLCanvasElement
    const d = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data
    let n = 0
    for (let i = 3; i < d.length; i += 4) if (d[i]! > 0) n++
    return n
  })

const toggle = (page: Page) => page.getByRole('checkbox', { name: '標準姿勢' })
const mid = (a: Pt, b: Pt) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 })
const dist = (a: Pt, b: Pt) => Math.hypot(a.x - b.x, a.y - b.y)

async function seekTo(page: Page, target: number) {
  const t = await seekVideo(page, target)
  await expect.poll(async () => Math.abs((await playheadT(page)) - t)).toBeLessThan(0.05)
  return t
}

/** 對齊誤差：標準骨架的髖中點對本人骨架的髖中點（px）、軀幹長比例。 */
function alignError(d: Drawn) {
  const g = d.ghost!
  const u = d.skeleton!
  const gHip = mid(g.left_hip!, g.right_hip!)
  const uHip = mid(u.left_hip!, u.right_hip!)
  const gTorso = dist(mid(g.left_shoulder!, g.right_shoulder!), gHip)
  const uTorso = dist(mid(u.left_shoulder!, u.right_shoulder!), uHip)
  return { hipPx: dist(gHip, uHip), torsoRatio: Math.abs(gTorso / uTorso - 1) }
}

test('打開「標準姿勢」後畫布多一副骨架；兩個時間點的手腕位置不同；開關可關掉', async ({ page }, info) => {
  const data = makeData()
  const errors = collectErrors(page)
  await mockApi(page, data, { video: true })
  await openAnalysis(page)
  await videoReady(page)
  const r1 = data.series.reps.find((r: { rep: number }) => r.rep === 1)

  // 預設關：畫布上只有本人骨架與編號
  await seekTo(page, r1.key_times.bottom)
  await expect(toggle(page)).not.toBeChecked()
  expect(await ghostOf(page)).toBeUndefined()
  await expect(page.getByTestId('ghost-caption')).toHaveCount(0)
  const inkOff = await inkTotal(page)

  await toggle(page).check()
  await expect.poll(async () => Object.keys((await ghostOf(page)) ?? {}).length).toBe(14)
  expect(await inkTotal(page)).toBeGreaterThan(inkOff + 500)

  // 兩個時間點：第 1 下的底部與頂點
  const wrists: Pt[] = []
  for (const [i, target] of [r1.key_times.bottom, r1.key_times.top].entries()) {
    const t = await seekTo(page, target)
    await expect.poll(async () => (await ghostOf(page))?.right_wrist).toBeTruthy()
    const d = await drawn(page)
    const err = alignError(d)
    console.log(`t=${t.toFixed(3)} 標準骨架右手腕 (${d.ghost!.right_wrist!.x.toFixed(1)}, ${d.ghost!.right_wrist!.y.toFixed(1)})；髖中點誤差 ${err.hipPx.toFixed(3)} px、軀幹長比例誤差 ${(err.torsoRatio * 100).toFixed(3)}%`)
    expect(err.hipPx).toBeLessThan(2)
    expect(err.torsoRatio).toBeLessThan(0.05)
    wrists.push(d.ghost!.right_wrist!)
    await page.screenshot({ path: info.outputPath(`ghost-t${i + 1}.png`) })
  }
  console.log(`兩個時間點標準骨架右手腕相距 ${dist(wrists[0]!, wrists[1]!).toFixed(1)} px`)
  expect(dist(wrists[0]!, wrists[1]!)).toBeGreaterThan(20)
  expect(wrists[1]!.y).toBeLessThan(wrists[0]!.y) // 頂點時手腕比較高

  // 示意聲明與動作檔出處
  const caption = page.getByTestId('ghost-caption')
  await expect(caption).toContainText('示意，不當判斷依據')
  await expect(page.getByTestId('ghost-source')).toContainText('啞鈴二頭彎舉')
  await expect(page.getByTestId('ghost-source').getByRole('link')).toHaveAttribute('href', /acefitness\.org/)
  await expect(page.getByTestId('ghost-reason')).toHaveCount(0)

  // 開關關掉：標準骨架和說明都不見，畫布回到原本
  await toggle(page).uncheck()
  await expect.poll(() => ghostOf(page)).toBeUndefined()
  await expect(caption).toHaveCount(0)
  expect(errors).toEqual([])
})

test('先紅後綠：無法對齊的那幾幀不畫標準骨架並顯示原因，不報錯；能對齊時照畫', async ({ page }, info) => {
  const data = makeData()
  const names: string[] = data.series.keypoint_names
  const LEFT_HIP = names.indexOf('left_hip')
  const RIGHT_SHOULDER = names.indexOf('right_shoulder')
  const [r1, r2, r3] = [1, 2, 3].map((n) => data.series.reps.find((r: { rep: number }) => r.rep === n))
  for (const f of data.series.frames) {
    // 第 2 下：左髖信心很高，但後端標它在畫面外（12/10 MediaPipe 實測的情況）
    if (f.t_sec >= r2.t_start && f.t_sec <= r2.t_end) {
      f.kp[LEFT_HIP][2] = 0.95
      f.in_frame = names.map((_, i) => i !== LEFT_HIP)
    }
    // 第 3 下：右肩信心低於門檻
    if (f.t_sec >= r3.t_start && f.t_sec <= r3.t_end) f.kp[RIGHT_SHOULDER][2] = 0.1
  }
  const errors = collectErrors(page)
  await mockApi(page, data, { video: true })
  await openAnalysis(page)
  await videoReady(page)
  await toggle(page).check()

  const reason = page.getByTestId('ghost-reason')
  await seekTo(page, r2.key_times.top)
  await expect(reason).toHaveAttribute('data-reason', 'out_of_frame')
  await expect(reason).toContainText('左髖在畫面外')
  expect(await ghostOf(page)).toEqual({})
  expect(Object.keys((await drawn(page)).skeleton ?? {}).length).toBeGreaterThan(10) // 本人骨架照畫
  await page.screenshot({ path: info.outputPath('ghost-out-of-frame.png') })

  await seekTo(page, r3.key_times.top)
  await expect(reason).toHaveAttribute('data-reason', 'low_confidence')
  await expect(reason).toContainText('右肩看不清楚')
  expect(await ghostOf(page)).toEqual({})

  // 能對齊的那一下照畫、原因消失
  await seekTo(page, r1.key_times.top)
  await expect(reason).toHaveCount(0)
  await expect.poll(async () => Object.keys((await ghostOf(page)) ?? {}).length).toBe(14)
  expect(errors).toEqual([])
})
