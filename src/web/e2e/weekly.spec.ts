import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

// 每週分析頁（mock）：Worker 回合約範例檔。數字一律跟範例檔比，不寫死在測試裡。
// 手機（390×844）與桌機（1280×800）各跑一次；截圖存在 test-results/ 底下（PR 附圖用）。

type Week = {
  week_start: string
  sessions: number
  sets: number
  reps: number
  top_errors: { rule_id: string; count: number }[]
  metrics: { tempo_eccentric_sec: number | null; lr_diff_deg: number | null }
}
type Weekly = { user_id: string; weeks: Week[] }

const FIXTURE = fileURLToPath(new URL('../../../contracts/fixtures/weekly_stats/demo_novice.json', import.meta.url))
const novice = JSON.parse(readFileSync(FIXTURE, 'utf8')) as Weekly
const WEEKLY_API = '**/api/users/*/weekly*'

const SIZES = [
  { width: 390, height: 844 },
  { width: 1280, height: 800 },
]

/** 範例檔裡的週，換成畫面上的「月/日」。 */
const label = (weekStart: string) => {
  const [, m, d] = weekStart.split('-')
  return `${Number(m)}/${Number(d)}`
}

/** 畫面上的數值：最多一位小數；沒有值是「—」。 */
const shown = (v: number | null) => (v === null ? '—' : String(Math.round(v * 10) / 10))

/** 每週前幾名加總（獨立算一次，不 import 畫面的程式）。 */
function expectedRanking(weeks: Week[]) {
  const sum = new Map<string, number>()
  for (const w of weeks) for (const e of w.top_errors) sum.set(e.rule_id, (sum.get(e.rule_id) ?? 0) + e.count)
  return [...sum].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
}

async function openWeekly(page: Page, userId: string) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  await page.addInitScript((id) => localStorage.setItem('gc.settings.userId', JSON.stringify(id)), userId)
  await page.goto('/weekly')
  await expect(page.getByTestId('weekly-page')).not.toHaveAttribute('data-state', 'loading')
  return errors
}

for (const viewport of SIZES) {
  test.describe(`每週分析 ${viewport.width}×${viewport.height}`, () => {
    test.use({ viewport })

    test('四週：長條、錯誤排名、節奏折線上的數字等於範例檔', async ({ page }, testInfo) => {
      expect(novice.weeks).toHaveLength(4)
      const errors = await openWeekly(page, 'demo_novice')
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('Weekly analysis')
      await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Weekly' })).toBeVisible()

      // 長條：每週兩根（次數、組數），旁邊的文字＝範例檔；高度跟數值成比例
      const bars = page.getByTestId('bar')
      await expect(bars).toHaveCount(novice.weeks.length * 2)
      const top = Math.max(...novice.weeks.map((w) => w.sets))
      const fullHeight = Number(
        await page.locator(`[data-testid=bar][data-value="${top}"] rect`).first().getAttribute('height'),
      )
      for (const w of novice.weeks)
        for (const kind of ['sessions', 'sets'] as const) {
          const bar = page.locator(`[data-testid=bar][data-week="${w.week_start}"][data-kind="${kind}"]`)
          await expect(bar.locator('text')).toHaveText(String(w[kind]))
          const h = Number(await bar.locator('rect').getAttribute('height'))
          expect(h).toBeCloseTo((w[kind] / top) * fullHeight, 1)
        }
      await expect(page.getByTestId('volume-chart').locator('text')).toContainText(novice.weeks.map((w) => label(w.week_start)))

      // 最常見錯誤：照加總多到少
      const ranking = expectedRanking(novice.weeks)
      const items = page.getByTestId('error-rank')
      await expect(items).toHaveCount(ranking.length)
      for (const [i, [rule, count]] of ranking.entries()) {
        await expect(items.nth(i)).toHaveAttribute('data-rule', rule)
        await expect(items.nth(i)).toContainText(`${count}×`)
      }

      // 節奏折線：有值的週標秒數、沒值的標「—」；線連起所有有值的點
      for (const w of novice.weeks) {
        const v = w.metrics.tempo_eccentric_sec
        await expect(page.locator(`[data-testid=tempo-point][data-week="${w.week_start}"] text`)).toHaveText(
          v === null ? '—' : `${shown(v)} s`,
        )
      }
      const withTempo = novice.weeks.filter((w) => w.metrics.tempo_eccentric_sec !== null).length
      const points = (await page.getByTestId('tempo-line').getAttribute('points'))!.trim().split(/\s+/)
      expect(points).toHaveLength(withTempo)
      await expect(page.getByTestId('tempo-no-trend')).toHaveCount(0)

      // 表格：每週一列，下數與左右差（度）也照範例檔
      const rows = page.locator('[data-testid=weekly-table] tbody tr')
      await expect(rows).toHaveCount(novice.weeks.length)
      for (const [i, w] of novice.weeks.entries()) {
        await expect(rows.nth(i).locator('td')).toHaveText([
          label(w.week_start),
          String(w.sessions),
          String(w.sets),
          String(w.reps),
          shown(w.metrics.tempo_eccentric_sec),
          shown(w.metrics.lr_diff_deg),
        ])
      }

      await page.screenshot({ path: testInfo.outputPath(`weekly-4weeks-${viewport.width}.png`), fullPage: true })

      // 切中文：標題、單位跟著換
      await page.goto('/settings')
      await page.getByRole('radio', { name: '中文' }).check()
      await page.getByRole('navigation', { name: '主選單' }).getByRole('link', { name: '每週' }).click()
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('每週分析')
      await expect(items.first()).toContainText(`${ranking[0]![1]} 次`)
      await page.screenshot({ path: testInfo.outputPath(`weekly-4weeks-zh-${viewport.width}.png`), fullPage: true })

      expect(errors).toEqual([])
    })

    test('empty 情境：顯示空狀態，不畫圖', async ({ page }, testInfo) => {
      await page.route(WEEKLY_API, (route) => {
        const url = new URL(route.request().url())
        url.searchParams.set('scenario', 'empty')
        return route.continue({ url: url.toString() })
      })
      const errors = await openWeekly(page, 'demo_novice')
      await expect(page.getByTestId('weekly-empty')).toBeVisible()
      await expect(page.getByTestId('weekly-empty')).toContainText('No training yet')
      await expect(page.getByTestId('volume-chart')).toHaveCount(0)
      await expect(page.getByTestId('tempo-chart')).toHaveCount(0)
      await page.screenshot({ path: testInfo.outputPath(`weekly-empty-${viewport.width}.png`), fullPage: true })
      expect(errors).toEqual([])
    })

    test('只有一週：照畫長條與數字，不畫趨勢線、不報錯', async ({ page }, testInfo) => {
      const last = novice.weeks.at(-1)!
      const oneWeek: Weekly = { ...novice, weeks: [last] }
      await page.route(WEEKLY_API, (route) => route.fulfill({ json: oneWeek }))
      const errors = await openWeekly(page, 'demo_novice')
      await expect(page.getByTestId('bar')).toHaveCount(2)
      await expect(page.locator('[data-testid=bar][data-kind=sessions] text')).toHaveText(String(last.sessions))
      await expect(page.locator('[data-testid=bar][data-kind=sets] text')).toHaveText(String(last.sets))
      await expect(page.getByTestId('tempo-point')).toHaveCount(1)
      await expect(page.locator('[data-testid=tempo-point] text')).toHaveText(`${shown(last.metrics.tempo_eccentric_sec)} s`)
      await expect(page.getByTestId('tempo-line')).toHaveCount(0)
      await expect(page.getByTestId('tempo-no-trend')).toBeVisible()
      await expect(page.getByTestId('error-rank')).toHaveCount(last.top_errors.length)
      await page.screenshot({ path: testInfo.outputPath(`weekly-1week-${viewport.width}.png`), fullPage: true })
      expect(errors).toEqual([])
    })
  })
}

test('後端回不合合約的資料或連不上：顯示錯誤與重試，不畫壞資料', async ({ page }) => {
  let scenario = 'broken'
  await page.route(WEEKLY_API, (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('scenario', scenario)
    return route.continue({ url: url.toString() })
  })
  await openWeekly(page, 'demo_novice')
  await expect(page.getByTestId('weekly-error')).toBeVisible()
  await expect(page.getByTestId('bar')).toHaveCount(0)

  // 恢復正常後按重試就畫得出來
  scenario = 'demo_novice'
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByTestId('bar')).toHaveCount(novice.weeks.length * 2)
})
