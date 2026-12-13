/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'
import { collectErrors, makeData, mockApi, openAnalysis, type Data } from './analysis.fixtures.ts'

// ROY-638 步驟 1，ROY-762 改成 HUD：這一下的檢查清單、看不到的項目（都收在「細節」裡）、AI 教練每句的查核結果。
// ROY-782（總結頁 prototype）：AI 教練的原句、每下小卡也收進「進階」（testid 還是 details）；主畫面的總結不標查核。
// 五種報告情境＝C1 的五份報告範例檔，原樣給畫面；斷言都拿範例檔逐句、逐列比，不照順序硬配。

/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON */
const SCENARIOS = ['all_verified', 'with_rewritten', 'with_undecidable', 'with_system1', 'rule_model_disagree'] as const
const SIZES = [
  { width: 390, height: 844 },
  { width: 1280, height: 800 },
]

const readReport = (name: string) =>
  JSON.parse(readFileSync(fileURLToPath(new URL(`../../../contracts/fixtures/report/${name}.json`, import.meta.url)), 'utf8'))

function withReport(name: string): Data {
  const data = makeData()
  data.report = readReport(name)
  return data
}

const num = (v: number) => String(Number(v.toFixed(2)))
const coach = (page: Page) => page.getByTestId('coach')
const card = (page: Page, n: number) => page.getByTestId('rep-strip').locator(`[data-rep="${n}"]`)
const zh = (page: Page) => page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
const row = (page: Page, checkId: string) => page.locator(`[data-check-row][data-check-id="${checkId}"]`)

/** 檢查清單、AI 教練的原句、每下小卡收在「進階」裡：打開。 */
async function openDetails(page: Page) {
  await page.getByTestId('details').locator('summary').click()
  await expect(page.getByTestId('checklist')).toBeVisible()
}

/** AI 教練欄裡內容是這句的那一行。 */
const lineOf = (page: Page, text: string) => coach(page).locator('li').filter({ has: page.locator('p, del').getByText(text, { exact: true }) })

/** 一列檢查清單要看得到：數值、門檻、模型機率（或沒有的原因）、查核結果、結論，全部對到範例檔那一列。 */
async function expectRow(page: Page, c: any) {
  const r = row(page, c.check_id)
  await expect(r).toHaveAttribute('data-outcome', c.outcome)
  await expect(r).toHaveAttribute('data-cross', c.cross_check.status)
  if (c.rule.value === null) await expect(r.locator('[data-rule-value]')).toHaveText('—')
  else await expect(r.locator('[data-rule-value]')).toContainText(num(c.rule.value))
  await expect(r.locator('[data-threshold]')).toContainText(`${c.rule.op} `)
  await expect(r.locator('[data-threshold]')).toContainText(num(c.rule.threshold))
  // 門檻還沒校正要明講（不是沒填的佔位字），也不能藏起來
  if (c.rule.value_status === 'proposed')
    await expect(r.locator('[data-value-status="proposed"]')).toHaveText(/^(Provisional threshold, not yet calibrated|暫定門檻，尚未校正)$/)
  // 被「或」條件觸發：列上是主條件的值（沒過門檻也是要改），要寫是哪個條件觸發的
  const or = /^or:(.+)$/.exec(c.rule.triggered_by ?? '')
  // 英文介面也不露代號（P2-11）：寫特徵的名稱（shoulder shift），不寫 shoulder_shift_norm
  if (or) {
    await expect(r.locator('[data-or-trigger]')).toContainText(or[1]!.replace(/_(norm|deg|sec|pct|max|min)$/, '').replace(/_/g, ' '))
    await expect(r.locator('[data-or-trigger]')).not.toContainText(or[1]!)
  }
  else await expect(r.locator('[data-or-trigger]')).toHaveCount(0)
  const model = r.locator('[data-model]')
  await expect(model).not.toBeEmpty()
  if (c.model?.probability != null) {
    await expect(model).toContainText(num(c.model.probability))
    await expect(model).toContainText(num(c.model.threshold_yes))
    await expect(model).toContainText(num(c.model.threshold_no))
  }
  await expect(r.locator('[data-cross-label]')).not.toBeEmpty()
  await expect(r.locator('[data-status]')).toHaveAttribute('data-status', { ok: 'ok', fix: 'fix', undecidable: 'unknown' }[c.outcome as string]!)
  // 沒有模型結果、看不到、算不出來：要寫原因，不留空
  if (c.cross_check.reason_code || c.rule.null_reason) await expect(r.locator('[data-reason]')).not.toBeEmpty()
}

for (const viewport of SIZES) {
  const tag = `${viewport.width}x${viewport.height}`
  test.describe(`檢查清單與 AI 教練 ${tag}`, () => {
    test.use({ viewport })

    for (const name of SCENARIOS) {
      test(`情境 ${name}：每一下的列數與內容、每句的查核結果、看不到的另列、沒有總分`, async ({ page }, info) => {
        // 每一下都點過、每列逐欄比對（約 170 個斷言）：機器忙時 30 秒不夠，給三倍時間（斷言不變）
        test.slow()
        const data = withReport(name)
        const report = data.report
        const errors = collectErrors(page)
        await mockApi(page, data)
        await openAnalysis(page)
        await openDetails(page)
        await expect(coach(page).locator('li').first()).toBeVisible()

        // ---- 檢查清單：每一下的列數＝範例檔那一下的 checks，每列內容對到那一列 ----
        for (const r of report.reps) {
          await card(page, r.rep).click()
          await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', String(r.rep))
          await expect(page.locator('[data-check-row]')).toHaveCount(r.checks.length)
          const shown = await page.locator('[data-check-row]').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.checkId))
          expect(shown).toEqual(r.checks.map((c: any) => c.check_id))
          for (const c of r.checks) await expectRow(page, c)
        }

        // ---- AI 教練：每句（含被移到 removed 的）一行，查核結果對到「那一句」的 verifier（不是照順序配） ----
        const sentences = [...report.claims, ...report.removed]
        await expect(coach(page).locator('li')).toHaveCount(sentences.length + report.omitted.length + 1)
        for (const s of report.claims) {
          const verdict = s.verifier.status === 'undecidable' ? 'blocked' : s.verifier.status
          await expect(lineOf(page, s.text), s.id).toHaveAttribute('data-verdict', verdict)
        }
        for (const s of report.removed) await expect(lineOf(page, s.text), s.id).toHaveAttribute('data-verdict', 'blocked')
        // 被攔下的劃掉；其他不劃
        await expect(coach(page).locator('del')).toHaveCount(sentences.filter((s: any) => s.verifier.status === 'undecidable' || report.removed.includes(s)).length)
        // 休息秒數直接顯示程式填的 rest_sec，自己一行、沒有查核標記
        await expect(coach(page).locator('li').last()).toContainText(String(report.sections.next_set.rest_sec))
        await expect(coach(page).locator('li').last()).toHaveAttribute('data-verdict', 'none')

        // ---- 看不到的項目：集中在另一區並寫原因 ----
        const nv = page.getByTestId('not-visible')
        await expect(nv.locator('[data-cannot-judge]')).toHaveCount(report.cannot_judge.length)
        for (const c of report.cannot_judge) await expect(nv.locator(`[data-cannot-judge="${c.topic}"] [data-reason]`)).toHaveText(c.reason)
        await expect(coach(page).locator('[data-cannot-judge]')).toHaveCount(0)

        // ---- 各情境特有的 ----
        if (name === 'with_rewritten') {
          await expect(lineOf(page, report.claims.find((c: any) => c.id === 's2').text)).toContainText(/rewritten after check|查核後改寫/i)
          await expect(lineOf(page, report.claims.find((c: any) => c.id === 's3').text)).toContainText(/verified|已查核/i)
        }
        if (name === 'with_undecidable' || name === 'rule_model_disagree') {
          const s2 = lineOf(page, report.claims.find((c: any) => c.id === 's2').text)
          await expect(s2).toContainText(/blocked by check|查核攔下/i)
          await expect(s2.locator('p').last()).not.toBeEmpty()
        }
        if (name === 'rule_model_disagree') {
          // 規則說有、模型說沒有的那一列：無法判斷＋原因
          const c = report.reps[0].checks.find((x: any) => x.check_id === 'r1:trunk_swing')
          expect(c.rule.flagged).toBe(true)
          expect(c.model.verdict).toBe('no')
          await card(page, 1).click()
          const r1 = row(page, 'r1:trunk_swing')
          await expect(r1).toHaveAttribute('data-outcome', 'undecidable')
          await expect(r1.locator('[data-status]')).toHaveText(/can't tell|無法判斷/i)
          await expect(r1.locator('[data-reason]')).toHaveText(/rule flagged it but the model said no|規則說有、模型說沒有/i)
          await expect(r1.locator('[data-cross-label]')).toHaveText(/disagree|不一致/i)
        }

        // 主畫面（分數、總結、做得好／要改、每一下）不標查核（ROY-782）：查核結果只在進階
        for (const id of ['score', 'summary', 'points', 'rep-list'])
          expect(await page.getByTestId(id).innerText(), id).not.toMatch(/verified|blocked|rewritten|check|查核|攔下/i)
        await card(page, report.reps[report.reps.length - 2].rep).click()
        await page.screenshot({ path: info.outputPath(`checklist-${name}-${tag}.png`), fullPage: true })
        expect(errors).toEqual([])
      })
    }
  })
}

test('報告還沒到：檢查清單、看不到的項目不顯示，AI 教練寫「還在準備」，其他面板照常', async ({ page }) => {
  const data = makeData()
  data.report = null
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(page.getByTestId('rep-strip').locator('[data-rep]')).toHaveCount(data.session.reps.length)
  await expect(page.locator('[data-panel="checklist"]')).toHaveCount(0)
  await expect(page.locator('[data-panel="not_visible"]')).toHaveCount(0)
  await expect(coach(page)).toHaveAttribute('data-report', 'missing')
  await expect(coach(page).locator('li')).toHaveCount(0)
})

/** 這份報告裡某條規則 outcome＝fix 的列。 */
const fixIds = (report: any, rule: string): string[] =>
  report.reps.flatMap((x: any) => x.checks).filter((c: any) => c.rule_id === rule && c.outcome === 'fix').map((c: any) => c.check_id)

test('小提醒：名額滿了（over_quota）和新手模式不列的（below_min_severity）都列出來，名額滿了的排前面，各寫原因（#80 的分法）', async ({ page }, info) => {
  await zh(page)
  const data = withReport('all_verified')
  const r = data.report
  r.omitted = [
    { rule_id: 'eccentric_fast', check_ids: fixIds(r, 'eccentric_fast'), reason: 'below_min_severity' },
    { rule_id: 'upper_arm_swing', check_ids: ['r5:upper_arm_swing'], reason: 'over_quota' },
  ]
  await mockApi(page, data)
  await openAnalysis(page)
  await openDetails(page)
  const minor = coach(page).locator('li').filter({ hasText: '小提醒' })
  await expect(minor).toHaveCount(2)
  await expect(minor.nth(0)).toContainText(`上臂晃動，${r.sections.overview.reps_counted} 下裡有 1 下`)
  await expect(minor.nth(0)).toContainText(`要改的名額滿了（最多 ${r.policy.max_to_fix} 項），沒列進要改`)
  await expect(minor.nth(1)).toContainText('下放太快')
  await expect(minor.nth(1)).toContainText('新手模式不列為要改')
  // 小提醒不是 AI 說出口的句子：沒有查核標記
  for (const i of [0, 1]) await expect(minor.nth(i)).toHaveAttribute('data-verdict', 'none')
  await page.screenshot({ path: info.outputPath('coach-omitted-zh.png') })
})

test('沒有 omitted 時沒有小提醒', async ({ page }) => {
  const data = withReport('all_verified')
  data.report.omitted = []
  await mockApi(page, data)
  await openAnalysis(page)
  await openDetails(page)
  await expect(coach(page).locator('li').first()).toBeVisible()
  await expect(coach(page).locator('li').filter({ hasText: /heads-up|小提醒/i })).toHaveCount(0)
})
