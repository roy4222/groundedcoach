/// <reference lib="dom" />
import { expect, test, type Page } from '@playwright/test'
import { collectErrors, deg, makeData, mockApi, openAnalysis, rep, seekVideo, videoReady, videoTime } from './analysis.fixtures.ts'

// ROY-676 步驟 2，ROY-762 改成 HUD：分數標頭、每下小卡、大角度與階段、這一下的數字（收在細節）。兩個尺寸各跑一次。
// ROY-782（總結頁 prototype）：每下小卡、大角度與階段、曲線都收進「進階」（testid 還是 details），要用時先打開。
const SIZES = [
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
]

const zh = (page: Page) => page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
const card = (page: Page, n: number) => page.getByTestId('rep-strip').locator(`[data-rep="${n}"]`)
const metric = (page: Page, key: string) => page.locator(`[data-panel="rep_numbers"] [data-metric="${key}"]`)
/** 數字、每下小卡收在「進階」裡：沒打開就打開。 */
async function openDetails(page: Page) {
  const details = page.getByTestId('details').locator('details')
  if (!(await details.evaluate((d) => (d as HTMLDetailsElement).open))) await details.locator('summary').click()
}

for (const viewport of SIZES) {
  const tag = `${viewport.width}x${viewport.height}`
  test.describe(`分析面板 ${tag}`, () => {
    test.use({ viewport })

    test('小卡數＝下數；要改的寫幾項和名稱（不寫 Fix 1）、沒計入的寫原因；點小卡跳到那一下，第幾下與數字跟著換', async ({ page }, info) => {
      await zh(page)
      const data = makeData()
      const errors = collectErrors(page)
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      await openDetails(page)
      await expect(page.getByTestId('rep-strip').locator('[data-rep]')).toHaveCount(data.session.reps.length)
      // 報告的狀態：第 4、5 下要改，其餘沒問題；第 7 下沒計入並寫原因
      const r5 = data.report.reps.find((r: { rep: number }) => r.rep === 5)
      // 大數字後面緊跟「項要改」（P1-9：不只一個「1」），下面一行是規則名
      await expect(card(page, 5).locator('[data-unit]')).toHaveText('項要改')
      await expect(card(page, 5)).toContainText(`${r5.n_issues}項要改`)
      await expect(card(page, 5)).toContainText('身體借力')
      await expect(card(page, 5)).not.toContainText(/fix/i)
      await expect(card(page, 1)).toContainText('沒問題')
      await expect(card(page, 7)).toContainText('沒算：組外的動作')
      // 每張卡下方的色條＝這一下的檢查數
      await expect(card(page, 5).locator('[data-status]')).toHaveCount(r5.checks.length)

      for (const n of [3, 5]) {
        await card(page, n).click()
        await expect.poll(async () => Math.abs((await videoTime(page)) - rep(data, n).t_start)).toBeLessThan(0.1)
        await expect(page.getByTestId('rep-position')).toHaveText(`第 ${n} 下／共 7 下`)
        await expect(card(page, n)).toHaveAttribute('aria-current', 'true')
        await openDetails(page)
        await expect(metric(page, 'rom_deg').locator('[data-value]')).toHaveText(deg(rep(data, n).metrics.rom_deg))
      }
      await page.screenshot({ path: info.outputPath(`panels-${tag}.png`), fullPage: true })
      expect(errors).toEqual([])
    })

    test('播放時階段的亮燈跟著時間換', async ({ page }) => {
      const data = makeData()
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      const big = page.getByTestId('big-angle')
      const r2 = data.series.reps.find((r: { rep: number }) => r.rep === 2)
      for (const p of r2.phases) {
        await seekVideo(page, (p.t_start + p.t_end) / 2)
        await expect(big).toHaveAttribute('data-phase-active', p.name)
      }
      // 從第 2 下開頭用 0.25 倍速播到這一下結束：頁面裡用 MutationObserver 記下每次亮的是哪一格（不靠固定的牆鐘時間抽樣），
      // 每個階段都要依序亮過。top 只有 0.15 秒，0.25 倍速下約 0.6 秒。
      await seekVideo(page, r2.t_start)
      await page.getByRole('button', { name: '0.25×' }).click()
      await page.evaluate(() => {
        const w = window as unknown as { __phases: string[] }
        w.__phases = []
        const el = document.querySelector('[data-testid="big-angle"]')!
        const record = () => {
          const on = el.getAttribute('data-phase-active')
          if (on && w.__phases.at(-1) !== on) w.__phases.push(on)
        }
        record()
        new MutationObserver(record).observe(el, { attributes: true, attributeFilter: ['data-phase-active'] })
      })
      await page.getByRole('button', { name: /^(play|播放)$/i }).click()
      await expect.poll(() => videoTime(page), { timeout: 20_000 }).toBeGreaterThan(r2.t_end + 0.05)
      await page.getByRole('button', { name: /^(pause|暫停)$/i }).click()
      const seen = await page.evaluate(() => (window as unknown as { __phases: string[] }).__phases)
      // 交界那一幀可能來回閃一下，所以要求「依序出現過」，不要求完全相等
      const expected = r2.phases.map((p: { name: string }) => p.name)
      let matched = 0
      for (const name of seen) if (name === expected[matched]) matched++
      expect(matched, `亮燈順序：${seen.join(' → ')}`).toBe(expected.length)
    })

    test('欄位由資料決定：metrics_meta 多一個指標，細節裡多一個數字', async ({ page }) => {
      const base = makeData()
      await mockApi(page, base)
      await openAnalysis(page)
      await openDetails(page)
      const n0 = await page.locator('[data-panel="rep_numbers"] [data-metric]').count()
      expect(n0).toBeGreaterThan(0)

      const data = makeData()
      data.session.metrics_meta.push({ key: 'e2e_hold_sec', label: 'Hold at top', unit: 'sec', description: 'e2e', null_reason: null })
      for (const r of data.session.reps) r.metrics.e2e_hold_sec = 0.4
      await page.unrouteAll()
      await mockApi(page, data)
      await openAnalysis(page)
      await openDetails(page)
      await expect(page.locator('[data-panel="rep_numbers"] [data-metric]')).toHaveCount(n0 + 1)
      await expect(page.locator('[data-panel="rep_numbers"]')).toContainText('Hold at top')
      await expect(metric(page, 'e2e_hold_sec').locator('[data-value]')).toHaveText('0.4 s')
    })

    test('null 顯示「—」不是 0；有值時顯示數字', async ({ page }) => {
      const data = makeData()
      // 範例：lr_diff_deg 是 null（原因 view_not_front）
      expect(rep(data, 1).metrics.lr_diff_deg).toBeNull()
      await mockApi(page, data)
      await openAnalysis(page)
      await openDetails(page)
      await expect(metric(page, 'lr_diff_deg').locator('[data-value]')).toHaveText('—')
      await expect(metric(page, 'lr_diff_deg')).toContainText(/front view|正面/i)
      await expect(metric(page, 'lr_diff_deg').locator('[data-value]')).not.toHaveText(/0/)

      const withValue = makeData()
      for (const r of withValue.session.reps) r.metrics.lr_diff_deg = 4.2
      withValue.session.metrics_meta.find((m: { key: string }) => m.key === 'lr_diff_deg').null_reason = null
      await page.unrouteAll()
      await mockApi(page, withValue)
      await openAnalysis(page)
      await openDetails(page)
      await expect(metric(page, 'lr_diff_deg').locator('[data-value]')).toHaveText('4.2°')
    })

    test('單位守門：單位改成公分，面板不顯示那個數字並留警告；合法單位照常顯示', async ({ page }) => {
      const data = makeData()
      data.session.metrics_meta.find((m: { key: string }) => m.key === 'rom_deg').unit = 'cm'
      await mockApi(page, data)
      await openAnalysis(page)
      await openDetails(page)
      await expect(page.getByTestId('unit-warning')).toBeVisible()
      // 警告列出的是指標的名稱，不是內部 key
      await expect(page.getByTestId('unit-warning')).toContainText(data.session.metrics_meta.find((m: { key: string }) => m.key === 'rom_deg').label)
      await expect(page.getByTestId('unit-warning')).not.toContainText('rom_deg')
      await expect(metric(page, 'rom_deg')).toHaveCount(0)
      await expect(page.locator('[data-panel="rep_numbers"]')).not.toContainText(/\bcm\b|公分/)
      await expect(metric(page, 'tempo_eccentric_sec').locator('[data-value]')).toHaveText(`${rep(data, 1).metrics.tempo_eccentric_sec} s`)

      await page.unrouteAll()
      await mockApi(page, makeData())
      await openAnalysis(page)
      await openDetails(page)
      await expect(page.getByTestId('unit-warning')).toHaveCount(0)
      await expect(metric(page, 'rom_deg').locator('[data-value]')).toHaveText(deg(rep(data, 1).metrics.rom_deg))
    })

    test('分數標頭是這組分數（ROY-782）；390 寬不橫向溢出；取景不合格時有提醒', async ({ page }, info) => {
      const data = makeData()
      data.session.framing = { ...data.session.framing, ok: false, hint_code: 'move_camera_back' }
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await expect(page.getByTestId('rep-list').locator('[data-rep-row]')).toHaveCount(data.session.reps.length)
      await expect(page.getByTestId('framing-hint')).toHaveText(/farther|遠一點/i)
      await expect(page.getByTestId('score')).toContainText('Score')
      await expect(page.getByTestId('score')).toHaveAttribute('data-score', /^\d+$/)
      await openDetails(page)
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
      expect(overflow).toBeLessThanOrEqual(0)
      await page.screenshot({ path: info.outputPath(`no-overflow-${tag}.png`), fullPage: true })
    })
  })
}

test('報告還沒到：小卡是等待色、寫「檢查中」，分數是「—」，曲線與階段照樣顯示', async ({ page }) => {
  const data = makeData()
  data.report = null
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(page.getByTestId('score')).toHaveAttribute('data-score', '')
  // 報告還在準備的提示在最上面（ROY-782：AI 教練收進進階，提示不能跟著藏起來）；逐下列表寫「檢查中」
  await expect(page.locator('[data-panel="header"]')).toContainText(/still being prepared/i)
  await expect(page.locator('[data-rep-row="1"]')).toContainText(/checking/i)
  await openDetails(page)
  await expect(card(page, 1).locator('[data-status]')).toHaveAttribute('data-status', 'wait')
  await expect(card(page, 1)).toContainText(/checking/i)
  await expect(page.getByTestId('coach')).toHaveAttribute('data-report', 'missing')
  await expect(page.locator('[data-panel="angle_chart"]')).toBeVisible()
  await expect(page.locator('[data-panel="phase"]')).toBeVisible()
})
