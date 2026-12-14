import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'

/**
 * ROY-796：左邊導覽列常駐的 AI 流程紀錄入口（Boss 找不到 log）。
 * 不在即時頁時點下去進入口頁 `/agent-log`：最近一組即時、最近的分析（訓練紀錄 API ＋每組報告的 job_id）、其他 MCP 呼叫。
 * 即時頁的部分（做到一半點下去進這一組）在 live-feedback.spec.ts。
 * 資料用 mock：demo_novice 的訓練紀錄（contracts/fixtures/history/demo_novice.json），報告都回 job-demo-0001。
 */

const HISTORY = JSON.parse(readFileSync(join(import.meta.dirname, '../../../contracts/fixtures/history/demo_novice.json'), 'utf8')) as {
  sessions: { session_id: string; report_available: boolean }[]
}

async function useSettings(page: Page, settings: Record<string, unknown>, storage: Record<string, string> = {}) {
  await page.addInitScript(
    ([s, raw]) => {
      for (const [k, v] of Object.entries(s)) localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
      for (const [k, v] of Object.entries(raw)) localStorage.setItem(k, v)
    },
    [settings, storage] as const,
  )
}

test.describe('1440×900', () => {
  test.use({ viewport: { width: 1440, height: 900 } })

  test('導覽列有 AI 流程紀錄；在別的頁點下去進入口頁：最近的分析、其他 MCP 呼叫；還沒有即時的紀錄時寫明', async ({ page }, info) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await useSettings(page, { userId: 'demo_novice' })
    await page.goto('/history')
    const link = page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'AI log' })
    await expect(link).toHaveAttribute('href', '/agent-log')
    await link.click()
    await expect(page).toHaveURL(/\/agent-log$/)
    await expect(link).toHaveAttribute('aria-current', 'page')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('AI pipeline log')
    await expect(page.getByTestId('agent-log-home-other')).toHaveAttribute('href', '/agent-log/other')
    await expect(page.getByTestId('agent-log-home-live-empty')).toBeVisible()
    // 最近的分析：最多 5 組（新到舊）；有報告的連到那組的流程紀錄（報告裡的 job_id），沒有報告的不給連結
    const rows = page.getByTestId('agent-log-home-analysis')
    const top = HISTORY.sessions.slice(0, 5)
    await expect(rows).toHaveCount(top.length)
    for (const [i, s] of top.entries()) {
      await expect(rows.nth(i)).toHaveAttribute('data-session-id', s.session_id)
      if (s.report_available) await expect(rows.nth(i).getByRole('link')).toHaveAttribute('href', '/agent-log/job-demo-0001')
      else await expect(rows.nth(i).getByRole('link')).toHaveCount(0)
    }
    await page.screenshot({ path: info.outputPath('agent-log-home-1440.png'), fullPage: true })
    // 點「其他 MCP 呼叫」進 /agent-log/other
    await page.getByTestId('agent-log-home-other').click()
    await expect(page).toHaveURL(/\/agent-log\/other$/)
    await expect(link).toHaveAttribute('aria-current', 'page')
    expect(errors).toEqual([])
  })

  test('做過一組即時（拿過 200）之後，入口頁列出最近一組即時，中文介面', async ({ page }) => {
    await useSettings(page, { lang: 'zh' }, { 'gc.live.lastLogSet': JSON.stringify({ key: '0b6f7b4e-1f6a-4c1e-9d2a-5d3e2b1a0c9f', exercise: 'bicep_curl', at: Date.parse('2026-12-14T07:29:00+08:00') }) })
    await page.goto('/agent-log')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('AI 流程紀錄')
    const live = page.getByTestId('agent-log-home-live')
    await expect(live).toHaveAttribute('href', '/agent-log/web-0b6f7b4e-1f6a-4c1e-9d2a-5d3e2b1a0c9f')
    await expect(live).toContainText('啞鈴彎舉')
    await expect(page.getByTestId('agent-log-home-other')).toContainText('其他 MCP 呼叫')
    await expect(page.getByRole('navigation', { name: '主選單' }).getByRole('link', { name: 'AI 流程' })).toHaveAttribute('aria-current', 'page')
  })
})

for (const width of [390, 360]) {
  test(`${width} 寬：底部導覽 8 項（含 AI 流程紀錄）在同一排，中英文的字都不換行、不超出自己那一格`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 })
    await page.goto('/')
    const links = page.getByRole('navigation', { name: 'Main' }).getByRole('link')
    await expect(links).toHaveCount(8)
    await expect(links.filter({ hasText: 'AI log' })).toHaveAttribute('href', '/agent-log')
    const tops = await links.evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)))
    expect(new Set(tops).size).toBe(1)
    for (const b of await links.evaluateAll((els) => els.map((e) => e.getBoundingClientRect().width))) expect(b).toBeGreaterThanOrEqual(44)
    for (const lang of ['en', 'zh']) {
      await page.evaluate((l) => localStorage.setItem('gc.settings.lang', JSON.stringify(l)), lang)
      await page.reload()
      const labels = await page
        .getByRole('navigation')
        .locator('a > span')
        .evaluateAll((els) =>
          els.map((s) => {
            const r = s.getBoundingClientRect()
            const a = s.parentElement!.getBoundingClientRect()
            // 一行的高度約是字級的 1.2–1.5 倍；超過 1.8 倍就是換行了
            const oneLine = r.height <= parseFloat(getComputedStyle(s).fontSize) * 1.8
            return { text: s.textContent, oneLine, inside: r.left >= a.left - 0.5 && r.right <= a.right + 0.5 }
          }),
        )
      expect(labels.filter((l) => !l.oneLine || !l.inside), `${lang}：換行或超出的字`).toEqual([])
    }
  })
}

test('320 寬：底部擠不下第 8 項（每項至少 44 px），AI 流程紀錄改放頁首，照樣點得到', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 })
  await page.goto('/')
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link')).toHaveCount(7)
  const head = page.getByTestId('header-agent-log')
  await expect(head).toBeVisible()
  await expect(head).toHaveAttribute('href', '/agent-log')
  const box = (await head.boundingBox())!
  expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44)
  await head.click()
  await expect(page).toHaveURL(/\/agent-log$/)
})
