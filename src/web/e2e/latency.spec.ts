/// <reference lib="dom" />
import { expect, test, type Page } from '@playwright/test'
import { z } from 'zod'
import { collectErrors, makeData, mockApi, openAnalysis, SESSION_ID, type Data } from './analysis.fixtures.ts'

// ROY-626 步驟 2：分析畫面最後一塊「每一步花多久」：報告 trace 的每一步一條長條（毫秒＝trace.stages、合計＝total_ms），
// 瀏覽器這端的上傳另列，可展開看每次 MCP 呼叫，「複製」出來的 JSON 過得了這裡的格式檢查。沒量到的步驟寫 TBD，不寫 0。

/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON */
const fmtMs = (ms: number) => `${Number(ms.toFixed(1))} ms`
const panel = (page: Page) => page.locator('[data-panel="progress"]')

/** 「複製」出來的 JSON 長這樣（給 C 區塊的延遲紀錄貼用）。stages 原樣是報告的 trace.stages。 */
const CallSchema = z.strictObject({ kind: z.enum(['tool', 'resource', 'prompt']), name: z.string().min(1), ms: z.number().min(0), ok: z.boolean(), stub: z.boolean() })
const StageSchema = z.object({
  id: z.string().min(1),
  name: z.object({ en: z.string().min(1), zh: z.string().optional() }),
  state: z.enum(['pending', 'running', 'done', 'failed', 'skipped']),
  ms: z.number().min(0).nullable(),
  tool_calls: z.array(CallSchema),
})
const CopiedSchema = z.strictObject({
  session_id: z.string().min(1),
  job_id: z.string().min(1),
  total_ms: z.number().min(0),
  stages: z.array(StageSchema).min(1),
  browser: z.strictObject({ upload_ms: z.number().min(0).nullable(), upload_status: z.number().int().nullable() }),
})

/** 把 trace 的時間搬到「現在」（範例檔是固定日期）：這樣在這個分頁上傳的那筆，時間才落在這個工作的範圍內。 */
function startAt(data: Data, t0: number) {
  const stages = data.report.trace.stages.filter((s: any) => s.started_at)
  const shift = t0 - Math.min(...stages.map((s: any) => Date.parse(s.started_at)))
  for (const s of stages) s.started_at = new Date(Date.parse(s.started_at) + shift).toISOString()
}

async function open(page: Page, data: Data) {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  await mockApi(page, data)
  // POST /api/jobs（上傳）：mockApi 沒接，這裡回合約的 202
  await page.route(
    (url) => url.pathname === '/api/jobs',
    (route) => route.fulfill({ status: 202, json: { job_id: data.report.trace.job_id } }),
  )
  await openAnalysis(page)
}

async function expand(page: Page) {
  const toggle = panel(page).locator('[data-latency-toggle]')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
}

/** 用畫面自己的 API client 上傳一次（同一個模組，getTimings() 會記到），回傳它記的那筆毫秒。 */
const uploadInPage = (page: Page) =>
  page.evaluate(async () => {
    const m = await import('/src/lib/api/client.ts' as string)
    await m.uploadWithProgress(new Blob(['e2e']), { exercise: 'bicep_curl', user_id: 'e2e-user' }, () => {})
    return m.getTimings().filter((x: any) => x.method === 'POST' && x.path === '/api/jobs').at(-1).ms as number
  })

test.describe('每一步花多久（耗時面板）', () => {
  test('排在最後、預設收合；展開後每一步一條長條：毫秒＝trace.stages、長度比例＝毫秒÷合計、合計＝total_ms', async ({ page }, info) => {
    const errors = collectErrors(page)
    const data = makeData()
    const trace = data.report.trace
    await open(page, data)
    // 排在最後：不算 analysis.spec 同時跑時臨時加的假面板（zz_e2e_*）
    const ids = await page.locator('[data-panel]').evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.panel ?? ''))
    expect(ids.filter((id) => !id.startsWith('zz_e2e')).at(-1)).toBe('progress')
    await expect(panel(page).locator('[data-latency-toggle]')).toHaveAttribute('aria-expanded', 'false')
    await expect(panel(page).locator('[data-stage]')).toHaveCount(0)
    await expand(page)
    await expect(panel(page).locator('[data-total-ms]')).toHaveAttribute('data-total-ms', String(trace.total_ms))
    await expect(panel(page).locator('[data-total-ms]')).toHaveText(`合計 ${fmtMs(trace.total_ms)}`)
    const rows = panel(page).locator('[data-stage]')
    await expect(rows).toHaveCount(trace.stages.length)
    for (const [i, s] of trace.stages.entries()) {
      const r = rows.nth(i)
      await expect(r).toHaveAttribute('data-stage', s.id)
      await expect(r).toContainText(s.name.zh ?? s.name.en)
      if (s.ms === null) {
        await expect(r.locator('[data-stage-ms]')).toHaveText('TBD')
        await expect(r.locator('[data-bar]')).toHaveCount(0)
        continue
      }
      await expect(r.locator('[data-stage-ms]')).toHaveText(fmtMs(s.ms))
      const bar = await r.locator('[data-bar]').boundingBox()
      const track = await r.locator('[data-bar-track]').boundingBox()
      expect(Math.abs((bar?.width ?? 0) / track!.width - s.ms / trace.total_ms)).toBeLessThan(0.01)
    }
    await page.setViewportSize({ width: 1280, height: 900 })
    await panel(page).screenshot({ path: info.outputPath('latency-panel.png') })
    expect(errors).toEqual([])
  })

  test('瀏覽器這端的上傳另列：沒上傳過寫 TBD；用畫面的 client 上傳一次後，顯示 getTimings() 記的那筆毫秒', async ({ page }) => {
    const errors = collectErrors(page)
    const data = makeData()
    startAt(data, Date.now() - 5_000)
    await open(page, data)
    await expand(page)
    const row = panel(page).locator('[data-browser-upload]')
    await expect(row).toHaveAttribute('data-ms', '')
    await expect(row).toContainText('TBD')
    const ms = await uploadInPage(page)
    // 收合再展開：面板在展開時讀 getTimings()
    await panel(page).locator('[data-latency-toggle]').click()
    await expand(page)
    await expect(row).toHaveAttribute('data-ms', String(ms))
    await expect(row).toContainText(fmtMs(ms))
    await expect(row).not.toContainText('TBD')
    expect(errors).toEqual([])
  })

  test('別次的上傳不算：上傳時間不在這個工作的範圍內（例：直接開昨天的報告），照樣寫 TBD、複製出來是 null', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    const data = makeData()
    startAt(data, Date.now() - 24 * 3600_000)
    await open(page, data)
    await uploadInPage(page)
    await expand(page)
    const row = panel(page).locator('[data-browser-upload]')
    await expect(row).toHaveAttribute('data-ms', '')
    await expect(row).toContainText('TBD')
    await panel(page).locator('[data-copy]').click()
    await expect(panel(page).locator('[data-copy]')).toHaveAttribute('data-copy-state', 'copied')
    const copied = JSON.parse(await page.evaluate(() => navigator.clipboard.readText()))
    expect(copied.browser).toEqual({ upload_ms: null, upload_status: null })
  })

  test('可展開看每次 MCP 呼叫：每一步的每一次都列出來，名字、種類、毫秒等於 tool_calls', async ({ page }) => {
    const data = makeData()
    const stages = data.report.trace.stages
    await open(page, data)
    await expand(page)
    const toggle = panel(page).locator('[data-mcp-toggle]')
    const total = stages.reduce((a: number, s: any) => a + s.tool_calls.length, 0)
    await expect(toggle).toContainText(String(total))
    await expect(panel(page).locator('[data-mcp-call]')).toHaveCount(0)
    await toggle.click()
    await expect(panel(page).locator('[data-mcp-call]')).toHaveCount(total)
    for (const s of stages.filter((s: any) => s.tool_calls.length)) {
      const calls = panel(page).locator(`[data-mcp-stage="${s.id}"] [data-mcp-call]`)
      await expect(calls).toHaveCount(s.tool_calls.length)
      for (const [i, c] of s.tool_calls.entries()) {
        await expect(calls.nth(i)).toHaveAttribute('data-mcp-call', c.name)
        await expect(calls.nth(i)).toHaveAttribute('data-kind', c.kind)
        await expect(calls.nth(i).locator('[data-call-ms]')).toHaveText(fmtMs(c.ms))
      }
    }
  })

  test('「複製」出來的 JSON 過得了格式檢查，內容就是報告的 trace＋瀏覽器上傳毫秒', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    const data = makeData()
    startAt(data, Date.now() - 5_000)
    await open(page, data)
    const ms = await uploadInPage(page)
    await expand(page)
    await panel(page).locator('[data-copy]').click()
    await expect(panel(page).locator('[data-copy]')).toHaveAttribute('data-copy-state', 'copied')
    const text = await page.evaluate(() => navigator.clipboard.readText())
    const copied = JSON.parse(text)
    expect(CopiedSchema.safeParse(copied).error?.issues ?? []).toEqual([])
    expect(copied.session_id).toBe(SESSION_ID)
    expect(copied.job_id).toBe(data.report.trace.job_id)
    expect(copied.total_ms).toBe(data.report.trace.total_ms)
    expect(copied.stages).toEqual(data.report.trace.stages)
    expect(copied.browser).toEqual({ upload_ms: ms, upload_status: 202 })
  })

  test('先紅後綠：範例把某一步的毫秒設成 null（沒量到），面板寫 TBD、不畫長條，不是 0', async ({ page }, info) => {
    const errors = collectErrors(page)
    const data = makeData()
    // 合約規定 done／failed 一定有 ms；「沒量到」的步驟只能是 skipped（或還沒跑）＋ms null
    const stage = data.report.trace.stages.find((s: any) => s.id === 'judge')
    Object.assign(stage, { state: 'skipped', ms: null })
    await open(page, data)
    await expand(page)
    const r = panel(page).locator('[data-stage="judge"]')
    await expect(r).toHaveAttribute('data-ms', '')
    await expect(r.locator('[data-stage-ms]')).toHaveText('TBD')
    await expect(r.locator('[data-stage-ms]')).not.toHaveText(/\b0 ms/)
    await expect(r.locator('[data-bar]')).toHaveCount(0)
    // 合計照樣是報告的 total_ms，不拿各步相加去湊；相加不等於合計時寫一句為什麼
    await expect(panel(page).locator('[data-total-ms]')).toHaveAttribute('data-total-ms', String(data.report.trace.total_ms))
    await expect(panel(page).locator('[data-sum-note]')).toBeVisible()
    await page.setViewportSize({ width: 1280, height: 900 })
    await panel(page).screenshot({ path: info.outputPath('latency-tbd.png') })
    expect(errors).toEqual([])
  })
})
