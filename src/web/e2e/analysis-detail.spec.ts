/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Locator, type Page } from '@playwright/test'
import { collectErrors, makeData, mockApi, openAnalysis, SESSION_ID, type Data } from './analysis.fixtures.ts'

// ROY-626 步驟 1：檢查清單每一列（和改寫過的句子）點開看得到憑什麼這樣說：
// 規則代號、量到的值、門檻、門檻值的狀態、出處（標題＋讀取日）；題目、每個選項的機率條、門檻；證據幀（點了放大、過期換占位）。
// 斷言全拿範例檔（contracts/fixtures/）的那一列比；要測「跟著資料變」的，就改範例再看畫面。

/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON */
const num = (v: number) => String(Number(v.toFixed(2)))
const ROLE_ZH: Record<string, string> = { bottom: '最低點', mid: '上升中段', top: '最高點' }
const RULE_ONLY = 'r1:eccentric_fast' // 沒問模型（no_model_result），規則類
const MODEL = 'r1:upper_arm_swing' // 規則＋模型，門檻值是 source
const PROPOSED = 'r1:trunk_swing' // 門檻值是 proposed

const checkOf = (data: Data, id: string) => data.report.reps.flatMap((r: any) => r.checks).find((c: any) => c.check_id === id)
const row = (page: Page, id: string) => page.locator(`[data-check-row][data-check-id="${id}"]`)

async function openZh(page: Page, data: Data) {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  await mockApi(page, data)
  await openAnalysis(page)
  await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', '1')
}

/** 點開一列，回傳展開區。 */
async function expand(page: Page, id: string): Promise<Locator> {
  const r = row(page, id)
  await r.locator('[data-expand]').click()
  const area = r.locator('[data-expand-area]')
  await expect(area).toBeVisible()
  return area
}

/** 規則那一塊：每個數字、狀態、出處都等於範例這一列。 */
async function expectRuleBasis(area: Locator, c: any, statusText: string) {
  const s = area.locator('[data-section="rule_basis"]')
  await expect(s.locator('[data-rule-id]')).toHaveText(c.rule_id)
  if (c.rule.value === null) await expect(s.locator('[data-measured]')).toHaveText('—')
  else await expect(s.locator('[data-measured]')).toContainText(num(c.rule.value))
  await expect(s.locator('[data-basis-threshold]')).toContainText(`${c.rule.op} ${num(c.rule.threshold)}`)
  await expect(s.locator('[data-basis-value-status]')).toHaveAttribute('data-basis-value-status', c.rule.value_status)
  await expect(s.locator('[data-basis-value-status]')).toHaveText(statusText)
  if (c.source) {
    const link = s.locator('[data-source-link]')
    await expect(link).toHaveText(c.source.title)
    await expect(link).toHaveAttribute('href', c.source.url)
    await expect(link).toHaveAttribute('target', '_blank')
    await expect(s.locator('[data-accessed]')).toHaveText(`讀取日 ${c.source.accessed}`)
  } else {
    await expect(s.locator('[data-source-link]')).toHaveCount(0)
    await expect(s.locator('[data-no-source]')).toBeVisible()
  }
}

/** 證據截圖：切到桌機寬（面板在影片右邊，不會被黏在上方的影片蓋住）再截這一塊。 */
async function shot(page: Page, el: Locator, path: string) {
  await page.setViewportSize({ width: 1280, height: 900 })
  await el.screenshot({ path })
}

/** 縮圖真的畫出來了（不是破圖）。 */
const drawn = (img: Locator) => img.evaluate((el) => (el as HTMLImageElement).complete && (el as HTMLImageElement).naturalWidth > 0)

test.describe('展開區：出處、模型機率、證據幀、原句', () => {
  test('規則類（沒問模型）：規則代號、量到的值、門檻、提案值、出處；沒有模型那塊；3 張證據幀照角色排', async ({ page }, info) => {
    const errors = collectErrors(page)
    const data = makeData()
    await openZh(page, data)
    const c = checkOf(data, RULE_ONLY)
    expect(c.model).toBeNull()
    const area = await expand(page, RULE_ONLY)
    await expectRuleBasis(area, c, '提案值')
    await expect(area.locator('[data-section="model_basis"]')).toHaveCount(0)
    const kfs = data.session.keyframes.filter((k: any) => k.rep === c.rep)
    const frames = area.locator('[data-keyframe]')
    await expect(frames).toHaveCount(3)
    for (const [i, role] of ['bottom', 'mid', 'top'].entries()) {
      const f = frames.nth(i)
      await expect(f).toHaveAttribute('data-keyframe', kfs.find((k: any) => k.role === role).id)
      await expect(f).toHaveAttribute('data-keyframe-state', 'ok')
      await expect(f).toContainText(ROLE_ZH[role]!)
      expect(await drawn(f.locator('[data-keyframe-thumb]'))).toBe(true)
    }
    await shot(page, row(page, RULE_ONLY), info.outputPath('rule-expanded.png'))
    expect(errors).toEqual([])
  })

  test('模型類：題目原文、每個選項的機率條（長度＝機率）、門檻 0.7／0.3 標「提案值，未校正」、來源值', async ({ page }, info) => {
    const errors = collectErrors(page)
    const data = makeData()
    await openZh(page, data)
    const c = checkOf(data, MODEL)
    const area = await expand(page, MODEL)
    await expectRuleBasis(area, c, '來源值')
    const m = area.locator('[data-section="model_basis"]')
    await expect(m).toContainText('模型回傳的選項機率')
    await expect(m.locator('[data-question]')).toHaveText(c.model.question_text)
    const options = Object.entries(c.model.probabilities as Record<string, number>)
    await expect(m.locator('[data-option]')).toHaveCount(options.length)
    for (const [key, p] of options) {
      const opt = m.locator(`[data-option="${key}"]`)
      await expect(opt.locator('[data-prob]')).toHaveText(num(p))
      const bar = await opt.locator('[data-prob-bar]').boundingBox()
      const track = await opt.locator('[data-prob-bar]').locator('..').boundingBox()
      expect(Math.abs(bar!.width / track!.width - p)).toBeLessThan(0.01)
    }
    const th = m.locator('[data-model-thresholds]')
    await expect(th).toContainText(num(c.model.threshold_yes))
    await expect(th).toContainText(num(c.model.threshold_no))
    await expect(th.locator('[data-threshold-tag]')).toHaveText('提案值，未校正')
    await shot(page, row(page, MODEL), info.outputPath('model-expanded.png'))
    expect(errors).toEqual([])
  })

  test('單選題（none／slight／large／cannot_tell）：每個選項有中文名和機率條；門檻寫「有這個錯」的機率', async ({ page }) => {
    const data = makeData()
    // C8：有 large 時只有 large 算「有」，probability＝probabilities.large；0.1 ≤ 0.3 是 no，跟原本這列（沒問題）一致
    const probs = { none: 0.6, slight: 0.25, large: 0.1, cannot_tell: 0.05 }
    Object.assign(checkOf(data, MODEL).model, { choice: 'none', probabilities: probs, probability: 0.1, verdict: 'no' })
    await openZh(page, data)
    const m = (await expand(page, MODEL)).locator('[data-section="model_basis"]')
    const names: Record<string, string> = { none: '沒有', slight: '輕微', large: '明顯', cannot_tell: '看不出來' }
    await expect(m.locator('[data-option]')).toHaveCount(4)
    for (const [key, p] of Object.entries(probs)) {
      const opt = m.locator(`[data-option="${key}"]`)
      await expect(opt).toContainText(names[key]!)
      await expect(opt.locator('[data-prob]')).toHaveText(num(p))
      const bar = await opt.locator('[data-prob-bar]').boundingBox()
      const track = await opt.locator('[data-prob-bar]').locator('..').boundingBox()
      expect(Math.abs(bar!.width / track!.width - p)).toBeLessThan(0.01)
    }
    await expect(m.locator('[data-model-thresholds]')).toContainText('「有這個錯」的機率')
  })

  test('先紅後綠：門檻值是 proposed 標「提案值」；範例改成 source，標示跟著變成「來源值」', async ({ page }) => {
    const data = makeData()
    expect(checkOf(data, PROPOSED).rule.value_status).toBe('proposed')
    await openZh(page, data)
    await expectRuleBasis(await expand(page, PROPOSED), checkOf(data, PROPOSED), '提案值')

    const changed = makeData()
    checkOf(changed, PROPOSED).rule.value_status = 'source'
    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await mockApi(page, changed)
    await page.reload()
    await expectRuleBasis(await expand(page, PROPOSED), checkOf(changed, PROPOSED), '來源值')
  })

  test('誰觸發（rule.triggered_by）：沒觸發不顯示；主條件寫特徵；「或」條件寫是哪個特徵', async ({ page }) => {
    const data = makeData()
    const rows = data.report.reps.flatMap((r: any) => r.checks)
    const orRow = rows.find((c: any) => c.rule.triggered_by?.startsWith('or:'))
    const primaryRow = rows.find((c: any) => c.rule.triggered_by === 'primary' && c.rep === orRow.rep)
      ?? rows.find((c: any) => c.rule.triggered_by === 'primary')
    expect(orRow).toBeTruthy()
    await openZh(page, data)
    expect(checkOf(data, MODEL).rule.triggered_by).toBeNull()
    await expect((await expand(page, MODEL)).locator('[data-triggered-by]')).toHaveCount(0)
    for (const c of [orRow, primaryRow]) {
      await page.locator(`[data-rep-chip="${c.rep}"]`).click()
      await expect(page.getByTestId('checklist')).toHaveAttribute('data-rep', String(c.rep))
      const tb = (await expand(page, c.check_id)).locator('[data-triggered-by]')
      await expect(tb).toHaveAttribute('data-triggered-by', c.rule.triggered_by)
      if (c.rule.triggered_by === 'primary') await expect(tb).toContainText(`主條件（${c.rule.feature}）`)
      else await expect(tb).toContainText(`「或」條件：${c.rule.triggered_by.slice(3)}`)
    }
  })

  test('出處跟著資料走（不是寫死的）：改標題、網址、讀取日畫面跟著變；沒有出處就寫沒有', async ({ page }) => {
    const data = makeData()
    checkOf(data, MODEL).source = { title: 'E2E source title', url: 'https://example.org/e2e-source', accessed: '2026-01-02' }
    checkOf(data, PROPOSED).source = null
    await openZh(page, data)
    await expectRuleBasis(await expand(page, MODEL), checkOf(data, MODEL), '來源值')
    await expectRuleBasis(await expand(page, PROPOSED), checkOf(data, PROPOSED), '提案值')
  })

  test('證據幀點了放大：對話框裡是同一張關鍵幀、取圖網址對到 session 的關鍵幀 id', async ({ page }) => {
    const errors = collectErrors(page)
    const data = makeData()
    const asked: string[] = []
    page.on('request', (r) => r.url().includes('/keyframes/') && asked.push(new URL(r.url()).pathname))
    await openZh(page, data)
    const area = await expand(page, MODEL)
    const first = area.locator('[data-keyframe]').first()
    await first.getByRole('button').click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await expect(dialog).toContainText('最低點')
    const large = dialog.locator('[data-keyframe-large]')
    expect(await drawn(large)).toBe(true)
    const thumbBox = await first.locator('[data-keyframe-thumb]').boundingBox()
    expect((await large.boundingBox())!.width).toBeGreaterThan(thumbBox!.width * 2)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    const ids = data.session.keyframes.filter((k: any) => k.rep === 1).map((k: any) => `/api/sessions/${SESSION_ID}/keyframes/${k.id}`)
    expect(new Set(asked)).toEqual(new Set(ids))
    expect(errors).toEqual([])
  })

  test('先紅後綠（關鍵幀過期）：404 與 media_expired 換成「已過期」占位並寫原因，不是破圖；正常那張照常顯示', async ({ page }, info) => {
    const errors = collectErrors(page)
    const data = makeData()
    await openZh(page, data)
    const [bottom, mid] = data.session.keyframes.filter((k: any) => k.rep === 1).map((k: any) => k.id)
    // 比 mockApi 晚註冊的 route 先比對：最低點回 404、上升中段回 410 media_expired，最高點走原本的 mock（200）
    await page.route(
      (url) => url.pathname.endsWith(`/keyframes/${bottom}`) || url.pathname.endsWith(`/keyframes/${mid}`),
      (route) =>
        route.request().url().endsWith(bottom)
          ? route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'gone' } } })
          : route.fulfill({ status: 410, json: { error: { code: 'media_expired', message: 'expired' } } }),
    )
    const area = await expand(page, MODEL)
    const frames = area.locator('[data-keyframe]')
    await expect(frames).toHaveCount(3)
    for (const i of [0, 1]) {
      const f = frames.nth(i)
      await expect(f).toHaveAttribute('data-keyframe-state', 'expired')
      await expect(f).toContainText('已過期')
      await expect(f.locator('[data-keyframe-why]')).toContainText('24 小時')
      await expect(f.locator('img')).toHaveCount(0)
    }
    await expect(frames.nth(2)).toHaveAttribute('data-keyframe-state', 'ok')
    expect(await drawn(frames.nth(2).locator('[data-keyframe-thumb]'))).toBe(true)
    // 展開區裡沒有任何沒畫出來的圖（破圖）
    for (const img of await area.locator('img').all()) expect(await drawn(img)).toBe(true)
    await shot(page, area.locator('[data-section="evidence_frames"]'), info.outputPath('keyframe-expired.png'))
    // 404／410 是 mock 故意回的，瀏覽器會記一筆「資源載入失敗」；除此之外不能有別的錯
    expect(errors.filter((e) => !/status of (404|410)/.test(e))).toEqual([])
  })

  test('證據幀照這一列指到的那幾張：只指最高點就只有一張（角色從 session 查）', async ({ page }) => {
    const data = makeData()
    const top = data.session.keyframes.find((k: any) => k.rep === 1 && k.role === 'top').id
    checkOf(data, MODEL).keyframes = [top]
    checkOf(data, PROPOSED).keyframes = []
    await openZh(page, data)
    const frames = (await expand(page, MODEL)).locator('[data-keyframe]')
    await expect(frames).toHaveCount(1)
    await expect(frames.first()).toHaveAttribute('data-keyframe', top)
    await expect(frames.first()).toContainText('最高點')
    const none = await expand(page, PROPOSED)
    await expect(none.locator('[data-keyframe]')).toHaveCount(0)
    await expect(none.locator('[data-no-frames]')).toBeVisible()
  })

  test('session 有合約不認得的單位（畫面照常顯示、另列警告）時，證據幀照樣查得到角色', async ({ page }) => {
    const errors = collectErrors(page)
    const data = makeData()
    data.session.metrics_meta[0].unit = 'cm'
    await openZh(page, data)
    const frames = (await expand(page, MODEL)).locator('[data-keyframe]')
    await expect(frames).toHaveCount(3)
    for (const [i, role] of ['bottom', 'mid', 'top'].entries()) await expect(frames.nth(i)).toContainText(ROLE_ZH[role]!)
    expect(errors).toEqual([])
  })

  test('其他讀不到的情況寫「載入失敗」和原因，也不是破圖：500、超過 10 秒沒回', async ({ page }) => {
    test.setTimeout(45_000)
    const data = makeData()
    await openZh(page, data)
    const [bottom, mid] = data.session.keyframes.filter((k: any) => k.rep === 1).map((k: any) => k.id)
    await page.route(
      (url) => url.pathname.endsWith(`/keyframes/${bottom}`),
      (route) => route.fulfill({ status: 500, json: { error: { code: 'internal', message: 'boom' } } }),
    )
    // 上升中段那張一直不回（後端卡住）
    await page.route((url) => url.pathname.endsWith(`/keyframes/${mid}`), () => new Promise<void>(() => {}))
    const frames = (await expand(page, MODEL)).locator('[data-keyframe]')
    await expect(frames.nth(0)).toHaveAttribute('data-keyframe-state', 'failed')
    await expect(frames.nth(0)).toContainText('載入失敗')
    await expect(frames.nth(0).locator('[data-keyframe-why]')).toContainText('internal')
    await expect(frames.nth(1)).toHaveAttribute('data-keyframe-state', 'loading')
    await expect(frames.nth(1)).toHaveAttribute('data-keyframe-state', 'failed', { timeout: 15_000 })
    await expect(frames.nth(1).locator('[data-keyframe-why]')).toContainText('timeout')
    for (const i of [0, 1]) await expect(frames.nth(i).locator('img')).toHaveCount(0)
    await expect(frames.nth(2)).toHaveAttribute('data-keyframe-state', 'ok')
  })

  test('已改寫的句子展開看得到原句（逐字等於範例的 original_text）；沒改寫的句子沒有展開鈕', async ({ page }) => {
    const errors = collectErrors(page)
    const data = makeData()
    data.report = JSON.parse(
      readFileSync(fileURLToPath(new URL('../../../contracts/fixtures/report/with_rewritten.json', import.meta.url)), 'utf8'),
    )
    const rewritten = data.report.claims.filter((s: any) => s.verifier.status === 'rewritten')
    expect(rewritten.length).toBeGreaterThan(0)
    await openZh(page, data)
    for (const s of data.report.claims) {
      const item = page.locator(`[data-sentence="${s.id}"]`)
      if (s.verifier.original_text === null) {
        await expect(item.locator('[data-expand]')).toHaveCount(0)
        continue
      }
      await item.locator('[data-expand]').click()
      await expect(item.locator('[data-original-text]')).toHaveText(s.verifier.original_text)
      await expect(item.locator('[data-sentence-text]')).toHaveText(s.text)
    }
    expect(errors).toEqual([])
  })
})
