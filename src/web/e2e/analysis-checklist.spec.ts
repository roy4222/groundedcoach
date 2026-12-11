/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Locator, type Page } from '@playwright/test'
import { collectErrors, makeData, mockApi, openAnalysis, rep, videoReady, videoTime, type Data } from './analysis.fixtures.ts'

// ROY-638 步驟 1：這一下的檢查清單、AI 建議（四段、每句的查核標記與根據）、看不到的項目。
// 五種報告情境＝C1 的五份報告範例檔，原樣給畫面；斷言都拿範例檔逐句、逐列比，不照順序硬配。

/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON */
const SCENARIOS = ['all_verified', 'with_rewritten', 'with_undecidable', 'with_system1', 'rule_model_disagree'] as const
const SECTIONS = ['overview', 'to_fix', 'did_well', 'next_set']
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

/** 範例檔裡每段指到的句子 id（跟畫面無關的寫法，拿來比對）。 */
function idsOf(report: any, key: string): string[] {
  const s = report.sections
  if (key === 'overview') return [s.overview.sentence_id]
  if (key === 'to_fix') return s.to_fix
  if (key === 'did_well') return s.did_well ? [s.did_well] : []
  return s.next_set.sentence_id ? [s.next_set.sentence_id] : []
}

const num = (v: number) => String(Number(v.toFixed(2)))
const advice = (page: Page) => page.getByTestId('advice')
const row = (page: Page, checkId: string) => page.locator(`[data-check-row][data-check-id="${checkId}"]`)

/** 這個元素中心點真的看得到（沒被黏在上方的影片蓋住）。 */
const notCovered = (el: Locator) =>
  el.evaluate((node) => {
    const r = node.getBoundingClientRect()
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + Math.min(r.height / 2, 16))
    return r.bottom > 0 && r.top < window.innerHeight && !!hit && node.contains(hit)
  })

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
  if (or) await expect(r.locator('[data-or-trigger]')).toContainText(or[1]!)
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
  test.describe(`檢查清單與 AI 建議 ${tag}`, () => {
    test.use({ viewport })

    for (const name of SCENARIOS) {
      test(`情境 ${name}：每一下的列數與內容、四段建議、句數＝標記數＝根據數、看不到的另列、沒有總分`, async ({ page }, info) => {
        const data = withReport(name)
        const report = data.report
        const errors = collectErrors(page)
        await mockApi(page, data)
        await openAnalysis(page)
        await expect(advice(page)).toBeVisible()

        // ---- 檢查清單：每一下的列數＝範例檔那一下的 checks，每列內容對到那一列 ----
        for (const r of report.reps) {
          await page.locator(`[data-rep-chip="${r.rep}"]`).click()
          await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', String(r.rep))
          await expect(page.locator('[data-check-row]')).toHaveCount(r.checks.length)
          const shown = await page.locator('[data-check-row]').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.checkId))
          expect(shown).toEqual(r.checks.map((c: any) => c.check_id))
          for (const c of r.checks) await expectRow(page, c)
        }

        // ---- AI 建議：四段照 sections 的順序 ----
        const order = await advice(page).locator('[data-advice-section]').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.adviceSection))
        expect(order).toEqual(SECTIONS)
        for (const key of SECTIONS) {
          const ids = await advice(page).locator(`[data-advice-section="${key}"] [data-sentence]`).evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.sentence))
          expect(ids, `${key} 段的句子`).toEqual(idsOf(report, key))
        }
        // 句數＝查核標記數＝根據數，而且等於範例檔
        const n = report.claims.length
        await expect(advice(page).locator('[data-sentence]')).toHaveCount(n)
        await expect(advice(page).locator('[data-badge]')).toHaveCount(n)
        await expect(advice(page).locator('[data-basis]')).toHaveCount(n)
        // 每句的標記與連結對到「那一句」的 verifier 與 check_ids（不是照順序配）
        for (const s of report.claims) {
          const li = advice(page).locator(`[data-sentence="${s.id}"]`)
          await expect(li.locator('[data-badge]')).toHaveAttribute('data-badge', s.verifier.status)
          const links = await li.locator('[data-check-link]').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.checkLink))
          expect(links, `${s.id} 的連結`).toEqual(s.check_ids)
          await expect(li.locator('[data-basis]')).toHaveAttribute('data-basis', s.check_ids.length ? 'checks' : 'other')
        }
        const totalLinks = report.claims.reduce((sum: number, s: any) => sum + s.check_ids.length, 0)
        await expect(advice(page).locator('[data-check-link]')).toHaveCount(totalLinks)
        // 要改的不超過 3 個；正常報告沒有「缺根據」
        const toFix = await advice(page).locator('[data-advice-section="to_fix"] [data-sentence]').count()
        expect(toFix).toBeLessThanOrEqual(3)
        expect(toFix).toBeLessThanOrEqual(report.policy.max_to_fix)
        await expect(page.locator('[data-missing-basis]')).toHaveCount(0)
        await expect(page.locator('[data-badge="no_basis"]')).toHaveCount(0)
        // 休息秒數直接顯示程式填的 rest_sec
        await expect(advice(page).locator('[data-rest-sec]')).toHaveAttribute('data-rest-sec', String(report.sections.next_set.rest_sec))
        await expect(advice(page).locator('[data-rest]')).toContainText(String(report.sections.next_set.rest_sec))

        // ---- 看不到的項目：集中在另一區並寫原因 ----
        const nv = page.getByTestId('not-visible')
        await expect(nv.locator('[data-cannot-judge]')).toHaveCount(report.cannot_judge.length)
        for (const c of report.cannot_judge) await expect(nv.locator(`[data-cannot-judge="${c.topic}"] [data-reason]`)).toHaveText(c.reason)
        await expect(advice(page).locator('[data-cannot-judge]')).toHaveCount(0)

        // ---- 各情境特有的 ----
        if (name === 'with_rewritten') {
          await expect(advice(page).locator('[data-sentence="s2"] [data-badge]')).toHaveAttribute('data-badge', 'rewritten')
          await expect(advice(page).locator('[data-sentence="s2"] [data-badge]')).toHaveText(/rewritten|已改寫/i)
          await expect(advice(page).locator('[data-sentence="s3"] [data-badge]')).toHaveText(/checked|已查核/i)
        }
        if (name === 'with_undecidable' || name === 'rule_model_disagree') {
          await expect(advice(page).locator('[data-sentence="s2"] [data-badge]')).toHaveText(/can't tell|無法判斷/i)
          await expect(advice(page).locator('[data-sentence="s2"] [data-sentence-reason]')).not.toBeEmpty()
        }
        if (name === 'rule_model_disagree') {
          // 規則說有、模型說沒有的那一列：無法判斷＋原因
          const c = report.reps[0].checks.find((x: any) => x.check_id === 'r1:trunk_swing')
          expect(c.rule.flagged).toBe(true)
          expect(c.model.verdict).toBe('no')
          await page.locator('[data-rep-chip="1"]').click()
          const r1 = row(page, 'r1:trunk_swing')
          await expect(r1).toHaveAttribute('data-outcome', 'undecidable')
          await expect(r1.locator('[data-status]')).toHaveText(/can't tell|無法判斷/i)
          await expect(r1.locator('[data-reason]')).toHaveText(/rule flagged it but the model said no|規則說有、模型說沒有/i)
          await expect(r1.locator('[data-cross-label]')).toHaveText(/disagree|不一致/i)
        }

        // 畫面沒有總分
        expect(await page.locator('body').innerText()).not.toMatch(/score|分數|總分|\/\s*100\b/i)
        await page.locator(`[data-rep-chip="${report.reps[report.reps.length - 2].rep}"]`).click()
        await page.screenshot({ path: info.outputPath(`checklist-${name}-${tag}.png`), fullPage: true })
        expect(errors).toEqual([])
      })
    }

    test('點建議裡的連結：切到那一下、捲到那一列並標亮、影片跳到那一下', async ({ page }, info) => {
      const data = withReport('all_verified')
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      for (const [id, n] of [['r5:eccentric_fast', 5], ['r4:trunk_swing', 4], ['r6:trunk_swing', 6]] as const) {
        const link = advice(page).locator(`[data-check-link="${id}"]`).first()
        await link.scrollIntoViewIfNeeded()
        await link.click()
        await expect(page.locator(`[data-rep-chip="${n}"]`)).toHaveAttribute('aria-pressed', 'true')
        await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', String(n))
        await expect.poll(async () => Math.abs((await videoTime(page)) - rep(data, n).t_start)).toBeLessThan(0.1)
        await expect(row(page, id)).toHaveAttribute('data-highlighted', 'true')
        await expect(page.locator('[data-check-row][data-highlighted="true"]')).toHaveCount(1)
        await expect.poll(() => notCovered(row(page, id))).toBe(true)
      }
      await page.screenshot({ path: info.outputPath(`checklist-link-${tag}.png`) })
      // 自己換到別的一下：不再標亮；回到第 6 下也不會又標亮
      await page.locator('[data-rep-chip="2"]').click()
      await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', '2')
      await expect(page.locator('[data-check-row][data-highlighted="true"]')).toHaveCount(0)
      await page.locator('[data-rep-chip="6"]').click()
      await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', '6')
      await expect(page.locator('[data-check-row][data-highlighted="true"]')).toHaveCount(0)
    })

    test('缺根據：要改的那句沒連到任何檢查 → 那句標「缺根據」，不當成正常句子', async ({ page }, info) => {
      const data = withReport('all_verified')
      const s2 = data.report.claims.find((s: any) => s.id === 's2')
      s2.check_ids = []
      await mockApi(page, data)
      await openAnalysis(page)
      const li = advice(page).locator('[data-sentence="s2"]')
      await expect(li.locator('[data-missing-basis]')).toBeVisible()
      await expect(li.locator('[data-missing-basis]')).toHaveText(/isn't linked to any check|沒有連到任何檢查/)
      await expect(li.locator('[data-badge]')).toHaveAttribute('data-badge', 'no_basis')
      await expect(li.locator('[data-badge]')).not.toHaveText(/checked|已查核/i)
      await expect(li.locator('[data-check-link]')).toHaveCount(0)
      // 只有這一句；其他句照常
      await expect(page.locator('[data-missing-basis]')).toHaveCount(1)
      await expect(advice(page).locator('[data-sentence="s3"] [data-badge]')).toHaveAttribute('data-badge', 'verified')
      await li.scrollIntoViewIfNeeded()
      await page.screenshot({ path: info.outputPath(`checklist-missing-basis-${tag}.png`), fullPage: true })
    })

    test('缺根據：做得好的那句什麼根據都沒有（沒有檢查、沒有哪幾下、沒有規則）也要標', async ({ page }) => {
      const data = withReport('all_verified')
      const s4 = data.report.claims.find((s: any) => s.id === 's4')
      Object.assign(s4, { check_ids: [], evidence: [], basis: { kind: 'none', rule: null, model: null } })
      await mockApi(page, data)
      await openAnalysis(page)
      await expect(advice(page).locator('[data-sentence="s4"] [data-missing-basis]')).toBeVisible()
      await expect(page.locator('[data-missing-basis]')).toHaveCount(1)
    })
  })
}

test('報告還沒到：檢查清單與建議不顯示，其他面板照常', async ({ page }) => {
  const data = makeData()
  data.report = null
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(page.locator('[data-rep-chip="1"]')).toHaveAttribute('data-status', 'pending')
  await expect(page.locator('[data-panel="checklist"]')).toHaveCount(0)
  await expect(page.locator('[data-panel="advice"]')).toHaveCount(0)
  await expect(page.locator('[data-panel="not_visible"]')).toHaveCount(0)
})

/** 把元素的頂端捲到黏在上方的影片正下方（截圖用：不被影片擋住）。 */
const scrollBelowVideo = (el: Locator) =>
  el.evaluate((node) => {
    const stage = document.querySelector('[data-testid="video-stage"]')!.getBoundingClientRect()
    window.scrollBy(0, node.getBoundingClientRect().top - stage.bottom - 8)
  })

/** 這份報告裡某條規則 outcome＝fix 的列。 */
const fixIds = (report: any, rule: string): string[] =>
  report.reps.flatMap((x: any) => x.checks).filter((c: any) => c.rule_id === rule && c.outcome === 'fix').map((c: any) => c.check_id)

/** 要改的是空的（那幾句拿掉），omitted 換成給的這幾條。 */
function emptyToFix(omitted: (report: any) => any[]): Data {
  const data = withReport('all_verified')
  const r = data.report
  const dropped = new Set(r.sections.to_fix)
  r.claims = r.claims.filter((c: any) => !dropped.has(c.id))
  r.sections.to_fix = []
  r.omitted = omitted(r)
  for (const o of r.omitted) expect(o.check_ids.length).toBeGreaterThan(0)
  return data
}

/** PM 看到的情況：新手預設最低嚴重度 medium，低嚴重度的 eccentric_fast 進 omitted，要改的是空的，每下卻標要改。 */
const minorOnly = () => emptyToFix((r) => [{ rule_id: 'eccentric_fast', check_ids: fixIds(r, 'eccentric_fast'), reason: 'below_min_severity' }])
/** 小問題＋名額滿了沒寫進去的（後者不是小問題）。 */
const mixed = () =>
  emptyToFix((r) => [
    { rule_id: 'eccentric_fast', check_ids: fixIds(r, 'eccentric_fast'), reason: 'below_min_severity' },
    { rule_id: 'trunk_swing', check_ids: fixIds(r, 'trunk_swing'), reason: 'over_quota' },
  ])

test('嚴重度低沒寫進建議的（below_min_severity）列在「其他小問題」；要改的是空的時說「沒有大問題要改」；點了切到那一下、標亮那一列', async ({ page }, info) => {
  const data = minorOnly()
  const errors = collectErrors(page)
  await mockApi(page, data)
  await openAnalysis(page)
  const toFix = advice(page).locator('[data-advice-section="to_fix"]')
  await expect(toFix).not.toContainText('Nothing to fix in this set.')
  await expect(toFix).toContainText('Nothing major to fix in this set.')
  await expect(toFix.locator('[data-omitted="more"]')).toHaveCount(0)
  const minor = toFix.locator('[data-omitted="minor"]')
  await expect(minor.getByRole('heading')).toHaveText('Other minor issues')
  await expect(minor.locator('[data-omitted-rule]')).toHaveCount(1)
  const ecc = data.report.omitted[0]
  const eccRow = data.report.reps.flatMap((x: any) => x.checks).find((c: any) => c.check_id === ecc.check_ids[0])
  const item = minor.locator('[data-omitted-rule="eccentric_fast"]')
  await expect(item).toContainText(eccRow.label)
  await expect(item.locator('[data-omitted-reason]')).toHaveText("Minor at your level, so it isn't in the advice.")
  await expect(item.locator('[data-omitted-link]')).toHaveCount(ecc.check_ids.length)
  // 小問題不是 AI 說出口的句子：不算進句子、也不算進句子的根據連結
  await expect(toFix.locator('[data-sentence]')).toHaveCount(0)
  await expect(minor.locator('[data-check-link]')).toHaveCount(0)
  await scrollBelowVideo(toFix)
  await page.screenshot({ path: info.outputPath('omitted-minor-en.png') })

  const id = ecc.check_ids[0]
  await item.locator(`[data-omitted-link="${id}"]`).click()
  await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', String(eccRow.rep))
  await expect(row(page, id)).toHaveAttribute('data-highlighted', 'true')
  await expect(row(page, id)).toHaveAttribute('data-outcome', 'fix')
  expect(errors).toEqual([])
})

test('名額滿了沒寫進建議的（over_quota）不是小問題：另列「其他也要改的」，也不說「沒有大問題」', async ({ page }) => {
  await mockApi(page, mixed())
  await openAnalysis(page)
  const toFix = advice(page).locator('[data-advice-section="to_fix"]')
  await expect(toFix).not.toContainText(/Nothing (major )?to fix/)
  const more = toFix.locator('[data-omitted="more"]')
  await expect(more.getByRole('heading')).toHaveText('Also to fix')
  await expect(more.locator('[data-omitted-rule]')).toHaveCount(1)
  await expect(more.locator('[data-omitted-rule="trunk_swing"] [data-omitted-reason]')).toHaveText('Left out to keep the advice short.')
  const minor = toFix.locator('[data-omitted="minor"]')
  await expect(minor.locator('[data-omitted-rule]')).toHaveCount(1)
  await expect(minor.locator('[data-omitted-rule="eccentric_fast"]')).toBeVisible()
})

test('「其他小問題」「其他也要改的」中文', async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  await mockApi(page, minorOnly())
  await openAnalysis(page)
  const toFix = advice(page).locator('[data-advice-section="to_fix"]')
  await expect(toFix).not.toContainText('這組沒有要改的。')
  await expect(toFix).toContainText('這組沒有大問題要改。')
  await expect(toFix.locator('[data-omitted="minor"]').getByRole('heading')).toHaveText('其他小問題')
  await expect(toFix.locator('[data-omitted-rule="eccentric_fast"] [data-omitted-reason]')).toHaveText('依你的程度這是小問題，沒寫進建議。')
  await scrollBelowVideo(toFix)
  await page.screenshot({ path: info.outputPath('omitted-minor-zh.png') })

  await mockApi(page, mixed())
  await openAnalysis(page)
  await expect(toFix.locator('[data-omitted="more"]').getByRole('heading')).toHaveText('其他也要改的')
  await expect(toFix.locator('[data-omitted-rule="trunk_swing"] [data-omitted-reason]')).toHaveText('為了讓建議簡短，沒寫進建議。')
})

test('要改的有句子時，omitted 列在句子下面；不認得的原因照原樣列出代號，不留空', async ({ page }) => {
  const data = withReport('all_verified')
  expect(data.report.sections.to_fix.length).toBeGreaterThan(0)
  const id = fixIds(data.report, 'eccentric_fast')[0]!
  data.report.omitted = [{ rule_id: 'eccentric_fast', check_ids: [id], reason: 'some_new_reason' }]
  await mockApi(page, data)
  await openAnalysis(page)
  const toFix = advice(page).locator('[data-advice-section="to_fix"]')
  await expect(toFix.locator('[data-sentence]')).toHaveCount(data.report.sections.to_fix.length)
  await expect(toFix.locator('[data-omitted="more"] [data-omitted-reason]')).toHaveText('Reason code: some_new_reason')
})

test('沒有 omitted 時不顯示這一塊', async ({ page }) => {
  const data = withReport('all_verified')
  data.report.omitted = []
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(advice(page).locator('[data-advice-section="to_fix"] [data-sentence]').first()).toBeVisible()
  await expect(advice(page).locator('[data-omitted]')).toHaveCount(0)
})
