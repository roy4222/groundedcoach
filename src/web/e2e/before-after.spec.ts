/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'
import { collectErrors, makeData, mockApi, openAnalysis, type Data } from './analysis.fixtures.ts'

// ROY-636（D8e6）修前／修後對照：左邊是 System 1（沒查核的簡單教練）的原文，右邊是查核後的句子，
// 被改寫、被刪除的句子標出來。資料全部來自 C1 的報告範例檔，經 mock API 給畫面（前端不寫死 System 1 的文字）。

/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON */
const SECTIONS = ['overview', 'to_fix', 'did_well', 'next_set'] as const
const SIZES = [
  { width: 390, height: 844 },
  { width: 1280, height: 800 },
]
/** 合約裡沒有 system1 的報告範例檔（system1 是 null）。 */
const WITHOUT_SYSTEM1 = ['all_verified', 'with_rewritten', 'with_undecidable', 'rule_model_disagree'] as const

const readReport = (name: string) =>
  JSON.parse(readFileSync(fileURLToPath(new URL(`../../../contracts/fixtures/report/${name}.json`, import.meta.url)), 'utf8'))

function withReport(name: string): Data {
  const data = makeData()
  data.report = readReport(name)
  return data
}

/**
 * 「含 System 1 對照」情境：with_rewritten（查核改寫 1 句、刪掉 1 句）＋ with_system1 的 system1 區塊。
 * 兩份都是合約範例檔、原樣拼起來；畫面的 client 會照合約再驗一次，拼壞了報告就進不來。
 */
function withCompare(): Data {
  const data = withReport('with_rewritten')
  data.report.system1 = readReport('with_system1').system1
  return data
}

/** 範例檔裡留下來的句子，照四段的順序（跟畫面無關的寫法，拿來比對）。 */
function keptIds(report: any): string[] {
  const s = report.sections
  return SECTIONS.flatMap((key) => {
    if (key === 'overview') return [s.overview.sentence_id]
    if (key === 'to_fix') return s.to_fix
    if (key === 'did_well') return s.did_well ? [s.did_well] : []
    return s.next_set.sentence_id ? [s.next_set.sentence_id] : []
  })
}

const panel = (page: Page) => page.getByTestId('before-after')
const before = (page: Page) => panel(page).locator('[data-side="before"]')
const after = (page: Page) => panel(page).locator('[data-side="after"]')
const textContent = (page: Page, selector: string) => panel(page).locator(selector).evaluate((el) => el.textContent)
/** 截面板的圖時，頁首與影片先不黏在上方（不然會蓋住面板上緣）；只影響截圖。 */
const UNSTICK = '.sticky { position: static !important; }'

for (const viewport of SIZES) {
  const tag = `${viewport.width}x${viewport.height}`
  test.describe(`修前／修後對照 ${tag}`, () => {
    test.use({ viewport })

    test('含 System 1 對照：左邊是 System 1 原文與模型名稱，右邊是查核後的句子；改寫、刪除的句數等於範例', async ({ page }, info) => {
      const data = withCompare()
      const report = data.report
      const s1 = report.system1
      const rewritten = report.claims.filter((s: any) => s.verifier.status === 'rewritten')
      const removed = report.removed
      // 範例本身：with_rewritten 改寫 s2、刪掉 s9（範例變了這裡會先紅，提醒重看斷言）
      expect(rewritten.map((s: any) => s.id)).toEqual(['s2'])
      expect(removed.map((s: any) => s.id)).toEqual(['s9'])

      const errors = collectErrors(page)
      await mockApi(page, data)
      await openAnalysis(page)
      await expect(page.getByTestId('advice')).toBeVisible()
      await expect(page.locator('[data-panel="before_after"]')).toHaveCount(1)

      // ---- 左邊：System 1 原文逐字、模型名稱讀 system1.model ----
      expect(await textContent(page, '[data-side="before"] [data-s1-text]')).toBe(s1.text)
      await expect(before(page).locator('[data-s1-model]')).toContainText(s1.model)
      await expect(before(page).locator('[data-s1-error]')).toHaveCount(0)
      await expect(before(page)).toContainText(/not checked|沒有查核/i)

      // ---- 右邊：留下來的句子照四段順序，再列被刪的；每句的狀態對到「那一句」的 verifier ----
      const shown = await after(page).locator('[data-ba-sentence]').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.baSentence))
      expect(shown).toEqual([...keptIds(report), ...removed.map((s: any) => s.id)])
      const byId = new Map(report.claims.map((s: any) => [s.id, s]))
      for (const id of keptIds(report)) {
        const s: any = byId.get(id)
        const li = after(page).locator(`[data-ba-sentence="${id}"]`)
        await expect(li).toHaveAttribute('data-ba-status', s.verifier.status)
        expect(await li.locator('[data-ba-text]').evaluate((el) => el.textContent)).toBe(s.text)
        if (s.verifier.status === 'rewritten') {
          // 改寫：原句劃掉、新句在後，附原因
          const orig = li.locator('[data-ba-original]')
          expect(await orig.evaluate((el) => el.textContent)).toBe(s.verifier.original_text)
          expect(await orig.evaluate((el) => el.tagName)).toBe('DEL')
          await expect(li.locator('[data-badge]')).toHaveText(/rewritten|已改寫/i)
          await expect(li.locator('[data-ba-reason]')).toHaveText(/claimed more reps|下數比實際/)
        } else {
          await expect(li.locator('[data-ba-original]')).toHaveCount(0)
        }
      }
      for (const s of removed) {
        const li = after(page).locator(`[data-ba-sentence="${s.id}"]`)
        await expect(li).toHaveAttribute('data-ba-status', 'removed')
        const text = li.locator('[data-ba-text]')
        expect(await text.evaluate((el) => el.textContent)).toBe(s.text)
        expect(await text.evaluate((el) => el.tagName)).toBe('DEL')
        await expect(li.locator('[data-ba-removed]')).toHaveText(/removed|刪除/i)
        await expect(li.locator('[data-ba-reason]')).toHaveText(/Praise is not allowed|不能只稱讚/)
      }

      // ---- 被攔下的句數：改寫＝範例的 rewritten 句數、刪除＝範例的 removed 句數 ----
      await expect(panel(page)).toHaveAttribute('data-rewritten-count', String(rewritten.length))
      await expect(panel(page)).toHaveAttribute('data-removed-count', String(removed.length))
      await expect(after(page).locator('[data-ba-status="rewritten"]')).toHaveCount(rewritten.length)
      await expect(after(page).locator('[data-ba-status="removed"]')).toHaveCount(removed.length)
      await expect(panel(page).locator('[data-ba-summary]')).toHaveText(/rewrote 1 .*removed 1/i)

      // 被刪的句子只出現在對照裡，不會混進 AI 建議
      for (const s of removed) await expect(page.getByTestId('advice').locator(`[data-sentence="${s.id}"]`)).toHaveCount(0)

      // ---- 並排：面板夠寬（桌機）時左右兩欄；手機上下排 ----
      const b = (await before(page).boundingBox())!
      const a = (await after(page).boundingBox())!
      if (viewport.width >= 900) {
        expect(b.x + b.width).toBeLessThanOrEqual(a.x + 1)
        expect(Math.abs(b.y - a.y)).toBeLessThan(2)
      } else {
        expect(b.y + b.height).toBeLessThanOrEqual(a.y + 1)
      }

      await panel(page).scrollIntoViewIfNeeded()
      await page.screenshot({ path: info.outputPath(`before-after-compare-${tag}.png`), fullPage: true })
      await panel(page).screenshot({ path: info.outputPath(`before-after-panel-${tag}.png`), style: UNSTICK })
      expect(errors).toEqual([])
    })

    test('先紅後綠：沒有 system1 的報告不顯示這個面板；有的才顯示', async ({ page }) => {
      for (const name of WITHOUT_SYSTEM1) {
        const data = withReport(name)
        expect(data.report.system1, `${name} 的 system1`).toBeNull()
        await page.unrouteAll({ behavior: 'ignoreErrors' })
        await mockApi(page, data)
        await openAnalysis(page)
        await expect(page.getByTestId('advice'), name).toBeVisible()
        await expect(page.locator('[data-panel="before_after"]'), name).toHaveCount(0)
        await expect(panel(page), name).toHaveCount(0)
      }
      // with_system1 原樣（查核全過、沒刪句）：面板出現，改寫 0、刪除 0
      const data = withReport('with_system1')
      expect(data.report.system1).not.toBeNull()
      await page.unrouteAll({ behavior: 'ignoreErrors' })
      await mockApi(page, data)
      await openAnalysis(page)
      await expect(panel(page)).toBeVisible()
      expect(await textContent(page, '[data-s1-text]')).toBe(data.report.system1.text)
      await expect(panel(page)).toHaveAttribute('data-rewritten-count', '0')
      await expect(panel(page)).toHaveAttribute('data-removed-count', '0')
      await expect(after(page).locator('[data-ba-sentence]')).toHaveCount(data.report.claims.length)
      await expect(after(page).locator('[data-ba-status="verified"]')).toHaveCount(data.report.claims.length)
    })
  })
}

test('報告還沒到：不顯示對照面板', async ({ page }) => {
  const data = withCompare()
  data.report = null
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(page.locator('[data-rep-chip="1"]')).toBeVisible()
  await expect(page.locator('[data-panel="before_after"]')).toHaveCount(0)
})

test('模型名稱讀 system1.model，不寫死', async ({ page }) => {
  const data = withCompare()
  data.report.system1.model = 'deepseek/deepseek-v4.1-flash-1017'
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(before(page).locator('[data-s1-model]')).toContainText('deepseek/deepseek-v4.1-flash-1017')
  await expect(before(page).locator('[data-s1-model]')).not.toContainText('gpt-4o-mini')
})

test('System 1 原文原樣：Markdown、emoji、換行都不轉換', async ({ page }) => {
  const data = withCompare()
  const raw = '**Great** job! 💪\n\n- Keep your back straight\n- Squeeze at the top\n\n<b>6/6</b> reps'
  data.report.system1.text = raw
  await mockApi(page, data)
  await openAnalysis(page)
  const text = before(page).locator('[data-s1-text]')
  expect(await text.evaluate((el) => el.textContent)).toBe(raw)
  // 不當成 Markdown／HTML 轉成粗體或清單；換行照原文
  await expect(text.locator('strong, b, li, ul')).toHaveCount(0)
  expect(await text.evaluate((el) => getComputedStyle(el).whiteSpace)).toBe('pre-wrap')
})

test('修後和 AI 建議面板顯示同一批句子：四段沒指到的句子兩邊都不列，也不算進改寫句數', async ({ page }) => {
  const data = withCompare()
  // s2（改寫的那句）留在 claims，但不放進 sections.to_fix
  data.report.sections.to_fix = data.report.sections.to_fix.filter((id: string) => id !== 's2')
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(page.getByTestId('advice')).toBeVisible()
  const shown = await after(page).locator('[data-ba-sentence]').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.baSentence))
  expect(shown).toEqual([...keptIds(data.report), 's9'])
  const inAdvice = await page.getByTestId('advice').locator('[data-sentence]').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.sentence))
  expect(shown.filter((id) => id !== 's9')).toEqual(inAdvice)
  await expect(panel(page)).toHaveAttribute('data-rewritten-count', '0')
})

test('缺根據：要改的那句沒連到任何檢查 → 修後也標「缺根據」並劃掉，和 AI 建議面板一致', async ({ page }) => {
  const data = withCompare()
  const s3 = data.report.claims.find((s: any) => s.id === 's3')
  expect(s3.verifier.status).toBe('verified')
  s3.check_ids = []
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(page.getByTestId('advice').locator('[data-sentence="s3"] [data-badge]')).toHaveAttribute('data-badge', 'no_basis')
  const li = after(page).locator('[data-ba-sentence="s3"]')
  await expect(li).toHaveAttribute('data-ba-status', 'no_basis')
  await expect(li.locator('[data-badge]')).toHaveAttribute('data-badge', 'no_basis')
  expect(await li.locator('[data-ba-text]').evaluate((el) => el.tagName)).toBe('DEL')
  // 其他句照常
  await expect(after(page).locator('[data-ba-sentence="s4"]')).toHaveAttribute('data-ba-status', 'verified')
})

test('被刪的句子沒有原因代號：改用查核器寫的原因，不留空', async ({ page }) => {
  const data = withCompare()
  Object.assign(data.report.removed[0].verifier, {
    status: 'verified',
    inner_verdict: 'supported',
    check: null,
    reason: 'Same as the done-well sentence s4.',
    reason_code: null,
    original_text: null,
  })
  await mockApi(page, data)
  await openAnalysis(page)
  const li = after(page).locator(`[data-ba-sentence="${data.report.removed[0].id}"]`)
  await expect(li).toHaveAttribute('data-ba-status', 'removed')
  await expect(li.locator('[data-ba-reason]')).toHaveText('Same as the done-well sentence s4.')
})

test('System 1 有原文也有 error（例：被截斷）：原文和 error 都顯示', async ({ page }) => {
  const data = withCompare()
  data.report.system1.error = 'Answer was cut off at the token limit.'
  await mockApi(page, data)
  await openAnalysis(page)
  expect(await textContent(page, '[data-s1-text]')).toBe(data.report.system1.text)
  await expect(before(page).locator('[data-s1-error]')).toHaveText(/Note: Answer was cut off at the token limit\./)
})

test('System 1 失敗（text 是 null）：左邊寫原因，右邊照常', async ({ page }) => {
  const data = withCompare()
  Object.assign(data.report.system1, { text: null, call_id: null, error: 'System 1 timed out after 30 s' })
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(panel(page)).toBeVisible()
  await expect(before(page).locator('[data-s1-text]')).toHaveCount(0)
  await expect(before(page).locator('[data-s1-error]')).toContainText('System 1 timed out after 30 s')
  await expect(before(page).locator('[data-s1-model]')).toContainText(data.report.system1.model)
  await expect(after(page).locator('[data-ba-sentence]')).toHaveCount(data.report.claims.length + data.report.removed.length)
})

test('中文介面：標題與標記換成中文', async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.setViewportSize({ width: 1280, height: 800 })
  await mockApi(page, withCompare())
  await openAnalysis(page)
  await expect(panel(page).locator('h2')).toHaveText('修前／修後對照')
  await expect(panel(page).locator('[data-ba-summary]')).toHaveText(/改寫 1 句.*刪除 1 句/)
  await expect(after(page).locator('[data-ba-sentence="s9"] [data-ba-removed]')).toHaveText('已刪除')
  await panel(page).scrollIntoViewIfNeeded()
  await panel(page).screenshot({ path: info.outputPath('before-after-panel-zh.png'), style: UNSTICK })
})
