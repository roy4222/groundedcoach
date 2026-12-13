/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'
import { collectErrors, makeData, mockApi, openAnalysis, SESSION_ID, videoReady, type Data } from './analysis.fixtures.ts'

// ROY-762（T5）：報告頁改版成轉播 HUD（左影片、右面板；AI 教練含小提醒；細節收合）。
// ROY-782（總結頁）：主畫面改成分數＋一段總結＋做得好／要改＋每一下；AI 教練的原句與查核、細節都收進「進階」（預設收起來）。
// 資料都是合約範例檔，經前端照合約驗過才進畫面；「格式有誤」那支用合約的 invalid 範例檔，畫面不繞過驗證。

/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON，測試會隨意改 */
const readReport = (name: string) =>
  JSON.parse(readFileSync(fileURLToPath(new URL(`../../../contracts/fixtures/report/${name}.json`, import.meta.url)), 'utf8'))

function withReport(name: string): Data {
  const data = makeData()
  data.report = readReport(name)
  return data
}

const zh = (page: Page) => page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))

/** AI 教練的原句收在「進階」裡（ROY-782）：打開。 */
const openAdvanced = (page: Page) => page.getByTestId('details').locator('summary').click()

/** AI 教練欄每一句：段名（第一個 span）、句子、查核標記、有沒有劃掉。 */
const coachLines = (page: Page) =>
  page
    .getByTestId('coach')
    .locator('li')
    .evaluateAll((els) =>
      els.map((li) => ({
        tag: li.querySelector('span')?.textContent ?? '',
        text: li.querySelector('p, del')?.textContent ?? '',
        struck: li.querySelector('del') !== null,
        verdict: (li as HTMLElement).dataset.verdict,
      })),
    )

/** 連續同一段的只留一個：拿來比「段的順序」。 */
const sectionsOf = (tags: string[]) => tags.filter((t, i) => t !== tags[i - 1])

/** 要改的是空的（那幾句拿掉），omitted 換成「下放太快」這條小問題（新手模式藏起來的）。PM 在 12/13 看到的情況。 */
function minorOnly(): { data: Data; n: number; total: number } {
  const data = withReport('all_verified')
  const r = data.report
  const dropped = new Set(r.sections.to_fix)
  r.claims = r.claims.filter((c: any) => !dropped.has(c.id))
  r.sections.to_fix = []
  const ids = r.reps.flatMap((x: any) => x.checks).filter((c: any) => c.rule_id === 'eccentric_fast' && c.outcome === 'fix').map((c: any) => c.check_id)
  expect(ids.length).toBeGreaterThan(0)
  r.omitted = [{ rule_id: 'eccentric_fast', check_ids: ids, reason: 'below_min_severity' }]
  return { data, n: new Set(ids.map((id: string) => id.split(':')[0])).size, total: r.sections.overview.reps_counted }
}

/** 每一條檢查都判不出（outcome＝undecidable）的報告：通過率的分母是 0。照合約仍是一份有效的報告。 */
function nothingJudged(): Data {
  const data = withReport('all_verified')
  const r = data.report
  for (const rep of r.reps) {
    Object.assign(rep, { status: 'undecidable', n_issues: 0 })
    for (const c of rep.checks) Object.assign(c, { outcome: 'undecidable', cross_check: { status: 'not_visible', reason_code: 'model_cannot_see', can_say: false } })
  }
  r.sections.next_set.focus_rule_id = null
  r.omitted = []
  for (const c of r.claims)
    if (['s2', 's3', 's5'].includes(c.id)) Object.assign(c.verifier, { status: 'undecidable', inner_verdict: 'unobservable', reason_code: 'model_cannot_see' })
  return data
}

test.describe('AI 教練（中文）', () => {
  test.beforeEach(({ page }) => zh(page))

  test('順序：要改 → 小提醒 → 這組 → 做得好 → 下一組；每句標查核結果，休息秒數自己一行', async ({ page }) => {
    const data = withReport('all_verified')
    const errors = collectErrors(page)
    await mockApi(page, data)
    await openAnalysis(page)
    await openAdvanced(page)
    await expect(page.getByTestId('coach').locator('li').first()).toBeVisible()
    const lines = await coachLines(page)
    expect(sectionsOf(lines.map((l) => l.tag))).toEqual(['要改', '小提醒', '這組', '做得好', '下一組'])
    // 最上面是要改的第一句（照報告的 sections.to_fix）
    const first = data.report.claims.find((c: any) => c.id === data.report.sections.to_fix[0])
    expect(lines[0]).toMatchObject({ tag: '要改', text: first.text, verdict: 'verified' })
    await expect(page.getByTestId('coach').locator('li').first()).toContainText('已查核')
    expect(lines.at(-1)).toMatchObject({ tag: '下一組', text: `休息 ${data.report.sections.next_set.rest_sec} 秒`, verdict: 'none' })
    expect(errors).toEqual([])
  })

  test('小提醒：新手模式藏起來的「下放太快」顯示成「小提醒：下放太快，計入 N 下裡有幾下」', async ({ page }, info) => {
    const { data, n, total } = minorOnly()
    // 範例檔計入 6 下、下放太快 1 下：分母是計入的下數，不寫成「1 下都有」（PM 第 3 輪）
    expect(n).toBeLessThan(total)
    await mockApi(page, data)
    await openAnalysis(page)
    // 總結（ROY-782）：要改的句子被拿掉（to_fix 是空的），最上面那一段照檢查清單一樣講得到要改的（不靠語言模型的句子）：
    // 身體借力錯最多下（第 4–6 下）排第一；只在 omitted 裡的「下放太快」也列在要改的點
    await expect(page.getByTestId('summary')).toContainText('不過身體站穩，只動手肘。')
    await expect(page.locator('[data-point="fix"]')).toHaveCount(2)
    await expect(page.locator('[data-point="fix"][data-rule="eccentric_fast"]')).toContainText('放下時慢一點，控制住')
    await openAdvanced(page)
    const lines = await coachLines(page)
    const minor = lines.filter((l) => l.tag === '小提醒')
    expect(minor.map((l) => `${l.tag}：${l.text}`)).toEqual([`小提醒：下放太快，${total} 下裡有 ${n} 下`])
    // 要改是空的：小提醒排第一個，沒有查核標記（不是 AI 說出口的句子）
    expect(lines[0]).toMatchObject({ tag: '小提醒', verdict: 'none' })
    await expect(page.getByTestId('coach').locator('li').first()).toContainText('模式不列為要改')
    await page.screenshot({ path: info.outputPath('coach-minor-zh.png') })
  })

  test('查核攔下的句子劃掉，排在同一段最後', async ({ page }) => {
    const data = withReport('with_undecidable')
    await mockApi(page, data)
    await openAnalysis(page)
    // 主畫面不標查核（ROY-782）：查核結果只在「進階」
    await expect(page.getByTestId('summary')).toBeVisible()
    for (const id of ['summary', 'points', 'rep-list']) await expect(page.getByTestId(id)).not.toContainText(/查核|攔下/)
    await openAdvanced(page)
    const s2 = data.report.claims.find((c: any) => c.id === 's2')
    expect(s2.verifier.status).toBe('undecidable')
    const blocked = page.getByTestId('coach').locator('li[data-verdict="blocked"]')
    await expect(blocked).toHaveCount(1)
    await expect(blocked.locator('del')).toHaveText(s2.text)
    await expect(blocked).toContainText('查核攔下')
    const lines = await coachLines(page)
    const toFix = lines.filter((l) => l.tag === '要改')
    expect(toFix.at(-1)).toMatchObject({ text: s2.text, struck: true, verdict: 'blocked' })
    expect(toFix.slice(0, -1).every((l) => !l.struck)).toBe(true)
  })

  test('頁面上沒有原始代號（rom_deg、rule_cannot_see、session 與工作代號…），細節展開、每一下都看過', async ({ page }) => {
    const data = withReport('with_undecidable')
    // 後端會寫進 reason_code 的代號：句子的依據行要對到中文
    data.report.claims.find((c: any) => c.id === 's2').verifier.reason_code = 'rule_cannot_see'
    expect(JSON.stringify(data.session)).toContain('rom_deg')
    await mockApi(page, data, { video: true })
    await openAnalysis(page)
    await videoReady(page)
    await page.getByTestId('details').locator('summary').click()
    const texts: string[] = []
    for (const r of data.session.reps) {
      await page.getByTestId('rep-strip').locator(`[data-rep="${r.rep}"]`).click()
      await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', String(r.rep))
      // 模型名稱（movenet_lightning、typesafe/jev-1…）不是原始代號，照原樣顯示，比對時拿掉
      texts.push(
        await page.getByTestId('analysis').evaluate((el) => {
          const copy = el.cloneNode(true) as HTMLElement
          for (const m of copy.querySelectorAll('[data-model-name]')) m.remove()
          return copy.textContent ?? ''
        }),
      )
    }
    const all = texts.join('\n')
    for (const code of ['rom_deg', 'rule_cannot_see', 'model_uncertain', 'view_not_supported', 'bicep_curl', 'eccentric_fast', SESSION_ID, data.report.trace.job_id])
      expect(all, code).not.toContain(code)
    // 一般的 snake_case 代號都不該出現
    expect(all.match(/\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/g) ?? []).toEqual([])
    await expect(page.getByTestId('coach')).toContainText('規則這一下量不到')
  })

  test('格式錯的報告：顯示「報告格式有誤」和複製按鈕，影片和每一下照常；不顯示報告內容', async ({ page, context }, info) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    const data = makeData()
    // 12/13 實測壞掉的那種：引用不能講的檢查，句子卻標已查核（合約 invalid 範例檔）
    data.report = readReport('invalid/verified_sentence_on_cannot_say_rows')
    await mockApi(page, data, { video: true })
    await openAnalysis(page)
    await videoReady(page)
    const bad = page.getByTestId('report-invalid')
    await expect(bad).toContainText('報告格式有誤')
    await expect(page.getByTestId('rep-strip').locator('[data-rep]')).toHaveCount(data.session.reps.length)
    await expect(page.getByTestId('coach').locator('li')).toHaveCount(0)
    for (const c of data.report.claims) await expect(page.getByTestId('analysis')).not.toContainText(c.text)
    await expect(page.getByTestId('score')).toHaveAttribute('data-score', '')
    await page.screenshot({ path: info.outputPath('report-invalid-zh.png') })
    // 複製：工作與 session 代號、合約不合的地方（畫面上不直接顯示代號）
    await expect(page.getByTestId('analysis')).not.toContainText(data.report.trace.job_id)
    await bad.getByRole('button', { name: '複製錯誤資訊' }).click()
    await expect(bad.getByRole('button')).toHaveText('已複製')
    const copied = await page.evaluate(() => navigator.clipboard.readText())
    expect(copied).toContain(`session_id: ${SESSION_ID}`)
    expect(copied).toContain(`job_id: ${data.report.trace.job_id}`)
    expect(copied).toContain('Report')
  })

  test('分數（ROY-782）：每一下滿分 100、錯一項扣 5 分、整組取平均；通過率搬進進階；每一下都看不清楚時是「—」', async ({ page }) => {
    const ok = withReport('all_verified')
    const reps = ok.report.reps.map((r: any) => r.checks.filter((c: any) => c.outcome !== 'undecidable'))
    const scores = reps.filter((judged: any[]) => judged.length).map((judged: any[]) => 100 - 5 * judged.filter((c) => c.outcome === 'fix').length)
    const want = Math.round(scores.reduce((a: number, b: number) => a + b, 0) / scores.length)
    const checks = ok.report.reps.flatMap((r: any) => r.checks).filter((c: any) => c.outcome !== 'undecidable')
    const rate = Math.round((100 * checks.filter((c: any) => c.outcome === 'ok').length) / checks.length)
    await mockApi(page, ok)
    await openAnalysis(page)
    await expect(page.getByTestId('score')).toHaveAttribute('data-score', String(want))
    await expect(page.getByTestId('score')).toContainText(`${want}分`)
    await expect(page.getByTestId('score')).toContainText('這組分數')
    await expect(page.getByTestId('pass-rate')).toBeHidden()
    await openAdvanced(page)
    await expect(page.getByTestId('pass-rate')).toHaveAttribute('data-rate', String(rate))
    await expect(page.getByTestId('pass-rate')).toContainText(`${rate}%`)

    await page.unrouteAll()
    await mockApi(page, nothingJudged())
    await openAnalysis(page)
    await expect(page.getByTestId('summary')).toHaveAttribute('data-mode', 'unseen')
    const score = page.getByTestId('score')
    await expect(score).toHaveAttribute('data-score', '')
    await expect(score.locator('header > div').last()).toHaveText(/^—\s*沒有分數$/)
    await openAdvanced(page)
    await expect(page.getByTestId('pass-rate')).toHaveAttribute('data-rate', '')
    await expect(page.getByTestId('pass-rate')).toContainText('看不到')
    await expect(page.getByTestId('pass-rate')).not.toContainText('%')
  })
})

// ROY-782 驗收：主畫面沒有任何查核字樣或記號。「進階」收起時，連收合鈕的標題也不能有（查核結果只在進階裡面）。
for (const lang of ['zh', 'en'] as const)
  test(`主畫面沒有查核字樣（${lang}）：進階收起時，整個面板的文字不含查核、verif、check`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem('gc.settings.lang', JSON.stringify(l)), lang)
    // 有被查核攔下、改寫過的句子的那一份：進階裡的 AI 教練欄會寫「查核攔下」，主畫面一個字都不能露
    await mockApi(page, withReport('with_undecidable'))
    await openAnalysis(page)
    await expect(page.getByTestId('summary')).toBeVisible()
    expect(await page.getByTestId('details').locator('details').evaluate((d) => (d as HTMLDetailsElement).open)).toBe(false)
    const text = await page.getByTestId('panels').innerText()
    expect(text).not.toMatch(/查核|verif|check/i)
  })

// 證據截圖：桌面 1440×900、手機 390×844（中文、有影片）。手機第一屏要看得到影片、分數、總結那一段（ROY-782）。
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
]) {
  const tag = `${viewport.width}x${viewport.height}`
  test.describe(tag, () => {
    test.use({ viewport })
    test(`版面 ${tag}：左影片右面板（手機上下）；第一屏看得到影片、分數、總結；進階平常收起來`, async ({ page }, info) => {
      await zh(page)
      const data = withReport('all_verified')
      const errors = collectErrors(page)
      await mockApi(page, data, { video: true })
      await openAnalysis(page)
      await videoReady(page)
      const firstLine = page.getByTestId('summary')
      await expect(firstLine).toBeVisible()
      const video = (await page.getByTestId('video').boundingBox())!
      const score = (await page.getByTestId('score').boundingBox())!
      const line = (await firstLine.boundingBox())!
      const panel = (await page.getByTestId('panels').locator('xpath=..').boundingBox())!
      // 第一屏（不捲動）：三樣都整個在畫面裡，而且在底部導覽與休息那一條上面
      const nav = await page.getByRole('navigation').boundingBox()
      const bottom = viewport.width < 1024 ? Math.min(nav!.y, (await page.getByTestId('rest-dock').boundingBox())!.y) : viewport.height
      for (const [name, b] of [['影片', video], ['分數', score], ['總結', line]] as const) {
        expect(b.y, name).toBeGreaterThanOrEqual(0)
        expect(b.y + b.height, name).toBeLessThanOrEqual(bottom)
      }
      if (viewport.width >= 1024) {
        expect(video.x + video.width).toBeLessThanOrEqual(panel.x + 1)
        expect(Math.round(panel.width)).toBe(440)
      } else {
        expect(video.y + video.height).toBeLessThanOrEqual(score.y)
        expect(Math.abs(video.width / video.height - 16 / 9)).toBeLessThan(0.05)
      }
      // 進階平常收起來：AI 原句、檢查清單看不到；展開後看得到
      await expect(page.getByTestId('checklist')).toBeHidden()
      await expect(page.getByTestId('coach')).toBeHidden()
      await page.screenshot({ path: info.outputPath(`report-hud-${tag}.png`) })
      await page.getByTestId('details').locator('summary').click()
      await expect(page.getByTestId('checklist')).toBeVisible()
      await expect(page.getByTestId('models')).toContainText(data.report.meta.model)
      // 這次用到的 MCP（ROY-762）：7 個 namespace 各一列，名稱照原樣，中文表頭
      const mcp = page.getByTestId('mcp')
      await expect(mcp.locator('[data-mcp-ns]')).toHaveCount(7)
      await expect(mcp.locator('th')).toHaveText(['MCP 服務', '呼叫次數', '失敗'])
      for (const ns of data.mcp.namespaces)
        await expect(mcp.locator(`[data-mcp-ns="${ns.namespace}"] [data-mcp-calls]`)).toHaveText(String(ns.calls))
      await page.getByTestId('details').locator('summary').scrollIntoViewIfNeeded()
      await page.screenshot({ path: info.outputPath(`report-hud-details-${tag}.png`) })
      expect(errors).toEqual([])
    })
  })
}
