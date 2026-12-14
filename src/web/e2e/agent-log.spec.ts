import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { testVideo } from './analysis.fixtures.ts'
import { serveVideo, series, SESSION_ID } from './slice.shared.ts'

// Agent 流程紀錄（ROY-787，mock）：Worker 回合約範例（12/13 21:40 真跑的一組，19 次 MCP、8 次 Judge）。
// 驗收：流程圖每一格加起來＝時間軸列數＝稽核列數；展開一列看得到決策模型的回答；頁面沒有 user_id。

const JOB = 'job_20261213134027_0e1e44f3'
const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i

test.use({ viewport: { width: 1440, height: 900 } })

test('流程圖、時間軸、展開一列（mock）', async ({ page }, info) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${JOB}`)
  const log = page.getByTestId('agent-log')
  await expect(log).toHaveAttribute('data-state', 'ready')

  // 時間軸：一列一次 MCP 呼叫
  const rows = page.locator('tr[data-row]')
  await expect(rows).toHaveCount(19)
  await expect(page.getByTestId('timeline-count')).toHaveText('19 列＝稽核檔裡這一組的 19 列')
  await expect(page.getByTestId('summary-mcp')).toContainText('19')
  await expect(page.getByTestId('summary-failed')).toContainText('0')
  await expect(page.locator('tr[data-failed]')).toHaveCount(0) // 這組照實 0 次失敗

  // 流程圖每一格的次數加起來＝時間軸列數
  const counts = await page.locator('[data-flow-count]').evaluateAll((els) => els.map((e) => Number(e.getAttribute('data-flow-count'))))
  expect(counts.reduce((a, b) => a + b, 0)).toBe(19)
  await expect(page.locator('[data-flow-ns="judge"]')).toHaveAttribute('data-flow-count', '8')
  await expect(page.locator('[data-flow-ns="verifier"]')).toHaveAttribute('data-flow-count', '0')
  await expect(page.getByTestId('verifier-in-process')).toHaveText('程式內查核（尚未經 MCP）')
  // 票：每一格寫經 MCP 呼叫幾次、平均花多久（有呼叫的格都要有「平均」）
  for (const ns of ['vision', 'judge', 'coach', 'profile', 'standards', 'session'])
    await expect(page.locator(`[data-flow-ns="${ns}"]`), `${ns} 格沒寫平均`).toContainText('平均')
  await expect(page.locator('[data-flow-ns="vision"]')).toContainText('平均 10.0 s')
  await expect(page.locator('[data-flow-ns="coach"]')).toContainText('平均 1 ms') // Coach 經 MCP 取提示詞的平均

  // 展開一列 Judge：6 題的回答與機率
  const judgeRow = rows.filter({ hasText: '第 6 下' })
  // 舊紀錄沒有 question_ids：結果欄照舊用 answers 的題數（ROY-807）
  await expect(judgeRow).toContainText('6 題答案')
  await judgeRow.getByRole('button', { name: '展開細節' }).click()
  const seq = await judgeRow.getAttribute('data-row')
  const detail = page.locator(`tr[data-detail="${seq}"]`)
  await expect(detail).toBeVisible()
  await expect(detail.locator('[data-answer]')).toHaveCount(6)
  await expect(detail.locator('[data-answer="torso_swing"]')).toContainText('none')
  await expect(detail).toContainText('google/gemini-decision-1-20261111')
  // 再點一次收起來
  await judgeRow.getByRole('button', { name: '展開細節' }).click()
  await expect(detail).toBeHidden()

  // Coach 取提示詞那列：展開看語言模型
  const coachRow = rows.filter({ hasText: 'coach_report' })
  await coachRow.click()
  await expect(page.locator(`tr[data-detail="${await coachRow.getAttribute('data-row')}"]`)).toContainText('qwen/qwen4-35b-a3b')

  // Verifier：擋下 2 句、放行 2 句
  await expect(page.locator('[data-verifier="blocked"] li')).toHaveCount(2)
  await expect(page.locator('[data-verifier="passed"] li')).toHaveCount(2)

  // 頁面上沒有 user_id、UUID
  const text = await page.locator('body').innerText()
  expect(text).not.toContain('user_id')
  expect(text).not.toMatch(UUID)
  await page.screenshot({ path: info.outputPath('agent-log.png'), fullPage: true })
  expect(errors).toEqual([])
})

test('報告頁不展開任何區塊就看得到、點得到流程紀錄的連結（mock，ROY-792）', async ({ page }, info) => {
  const clip = await testVideo(page, series.duration_sec)
  await serveVideo(page, clip)
  await page.goto(`/report/${SESSION_ID}`)
  await expect(page.getByTestId('analysis')).toBeVisible()
  const link = page.getByTestId('agent-log-link')
  await expect(link).toBeVisible()
  // 「進階」照舊收著：連結不在折疊裡
  expect(await page.getByTestId('details').locator('details').evaluate((d) => (d as HTMLDetailsElement).open)).toBe(false)
  await page.screenshot({ path: info.outputPath('report-agent-log-link.png') })
  await link.click()
  await expect(page).toHaveURL(/\/agent-log\/[^/]+$/)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  await expect(page.locator('tr[data-row]')).toHaveCount(19)
})

test('Coach 的語言模型失敗：取提示詞那列標色、失敗數算進去（mock 改範例）', async ({ page }) => {
  const done = JSON.parse(readFileSync(new URL('../../../contracts/fixtures/mcp_calls/done.json', import.meta.url), 'utf8'))
  const broken = { ...done, llm: done.llm.map((l: Record<string, unknown>) => ({ ...l, ok: false })) }
  await page.route('**/api/jobs/*/mcp/calls', (route) => route.fulfill({ json: broken }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${JOB}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  const coachRow = page.locator('tr[data-row]').filter({ hasText: 'coach_report' })
  await expect(coachRow).toHaveAttribute('data-failed', 'true')
  await expect(page.locator('tr[data-failed]')).toHaveCount(1)
  await expect(page.getByTestId('summary-failed')).toContainText('1')
  await expect(coachRow).toContainText('語言模型失敗')
})

test('決策模型那站被跳過（動作沒有題庫，ROY-785）：Judge 格寫「整站 略過」，不寫 0 ms、平均（mock 改範例，ROY-798）', async ({ page }) => {
  const done = JSON.parse(readFileSync(new URL('../../../contracts/fixtures/mcp_calls/done.json', import.meta.url), 'utf8'))
  const skipped = {
    ...done,
    stages: done.stages.map((s: { id: string }) => (s.id === 'judge' ? { ...s, state: 'skipped', ms: 0 } : s)),
    // 跳過的站沒有呼叫：拿掉 Judge 的列，seq 照合約重編成從 1 起連續
    calls: done.calls
      .filter((c: { namespace: string }) => c.namespace !== 'judge')
      .map((c: Record<string, unknown>, i: number) => ({ ...c, seq: i + 1 })),
    judge: [],
  }
  await page.route('**/api/jobs/*/mcp/calls', (route) => route.fulfill({ json: skipped }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${JOB}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  const judge = page.locator('[data-flow-ns="judge"]')
  await expect(judge).toHaveAttribute('data-flow-count', '0')
  await expect(judge).toContainText('整站 略過')
  await expect(judge).not.toContainText('0 ms')
  await expect(judge).not.toContainText('平均')
  await expect(page.locator('[data-flow-ns="coach"]')).toContainText('整站 4.9 s') // 照常跑完的站照舊寫耗時
  await expect(page.locator('tr[data-row]')).toHaveCount(done.calls.length - 8)
})

// ---- 即時那組（ROY-781 第 3b 階段）：/agent-log/web-<set_key>，每 2 秒自動更新 ----------------------

const SET = 'web-1b4e28ba-2fa1-41d2-883f-0016d3cca427'
const SEVEN = ['vision', 'standards', 'judge', 'verifier', 'profile', 'session', 'coach']

/** 後端 build_live 的樣子：每一下兩列（judge_ask_live_rep、verifier_check_rep），只有稽核、沒有報告。 */
function liveCalls(reps: number) {
  const calls = []
  for (let rep = 1; rep <= reps; rep++) {
    const t = (rep - 1) * 3000
    calls.push(
      { seq: calls.length + 1, ts: new Date(Date.UTC(2026, 11, 14, 8, 0, 3) + t).toISOString(), t_ms: t, kind: 'tool',
        name: 'judge_ask_live_rep', namespace: 'judge', ok: true, ms: 1450.5,
        arg_keys: ['session_id', 'exercise', 'rep', 'keyframe_ids', 'view'], rep, step_id: 'live_rep' },
      { seq: calls.length + 2, ts: new Date(Date.UTC(2026, 11, 14, 8, 0, 3) + t).toISOString(), t_ms: t + 1447.3,
        kind: 'tool', name: 'verifier_check_rep', namespace: 'verifier', ok: true, ms: 3.2,
        arg_keys: ['exercise', 'rep_row', 'judge_results'], rep, step_id: 'live_rep' },
    )
  }
  return { job_id: SET, session_id: SET, exercise: null, started_at: '2026-12-14T08:00:01.549Z', total_ms: null,
    reps_counted: null, namespaces: SEVEN, stages: [], calls, judge: [], llm: [], verifier: null }
}

/** 假後端：第一次讀起 1 秒內回一下（2 列），之後回兩下（4 列）。用時間不用次數：開發模式的 StrictMode
 * 一開頁會連讀兩次（第一次取消），用次數的話第一個畫面就是 4 列。回傳目前被讀了幾次。 */
async function fakeLiveSet(page: import('@playwright/test').Page) {
  const seen = { n: 0, firstAt: 0 }
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => {
    seen.n += 1
    seen.firstAt ||= Date.now()
    return route.fulfill({ json: liveCalls(Date.now() - seen.firstAt < 1000 ? 1 : 2) })
  })
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  return seen
}

test('即時那組：標題寫即時，每 2 秒自動更新，第二次多兩列，2–3 秒內次數變多；按暫停就不再讀', async ({ page }, info) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  const seen = await fakeLiveSet(page)
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('即時這組的 AI 流程紀錄')
  await expect(page.getByTestId('summary-mcp')).toContainText('2')
  await expect(page.locator('tr[data-row]')).toHaveCount(2)
  await expect(page.getByTestId('auto-refresh')).toContainText('每 2 秒自動更新')

  // 第二次回應多兩列：3 秒內畫面上的次數跟著變多（第一次讀到之後 2 秒會再讀）
  await expect(page.getByTestId('summary-mcp')).toContainText('4', { timeout: 3000 })
  await expect(page.locator('tr[data-row]')).toHaveCount(4)
  await expect(page.locator('[data-flow-ns="judge"]')).toHaveAttribute('data-flow-count', '2')
  await expect(page.locator('[data-flow-ns="verifier"]')).toHaveAttribute('data-flow-count', '2')
  await expect(page.getByTestId('verifier-in-process')).toHaveCount(0) // Verifier 經 MCP 的次數 > 0：不寫「程式內查核」
  await expect(page.locator('tr[data-row]').filter({ hasText: 'verifier_check_rep' }).first()).toContainText('第 1 下')
  await expect(page.getByTestId('verifier')).toContainText('即時這組沒有報告')
  await page.screenshot({ path: info.outputPath('agent-log-live.png'), fullPage: true })

  // 暫停：之後不再讀
  await page.getByRole('button', { name: '暫停自動更新' }).click()
  await expect(page.getByTestId('auto-refresh')).toContainText('已暫停自動更新')
  const paused = seen.n
  await page.waitForTimeout(2500)
  expect(seen.n).toBe(paused)
  // 繼續：又開始讀
  await page.getByRole('button', { name: '繼續自動更新' }).click()
  await expect.poll(() => seen.n, { timeout: 3000 }).toBeGreaterThan(paused)
  expect(errors).toEqual([])
})

test('即時那組：分頁藏起來就不讀，回到分頁再繼續', async ({ page }) => {
  const seen = await fakeLiveSet(page)
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('summary-mcp')).toContainText('4', { timeout: 3000 })
  const setHidden = (hidden: boolean) =>
    page.evaluate((h) => {
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => h })
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (h ? 'hidden' : 'visible') })
      document.dispatchEvent(new Event('visibilitychange'))
    }, hidden)
  await setHidden(true)
  const hiddenAt = seen.n
  await page.waitForTimeout(2500)
  expect(seen.n).toBe(hiddenAt)
  await setHidden(false)
  await expect.poll(() => seen.n, { timeout: 3000 }).toBeGreaterThan(hiddenAt)
})

test('一般工作（job_…）不自動更新、沒有自動更新的開關', async ({ page }) => {
  const urls: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('/mcp/calls')) urls.push(r.url())
  })
  await page.goto(`/agent-log/${JOB}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  const ready = urls.length
  await page.waitForTimeout(2500)
  expect(urls.length).toBe(ready)
  await expect(page.getByTestId('auto-refresh')).toHaveCount(0)
})

// ---- ROY-792：即時那組的小修（時間軸照 seq、404 也重讀、Judge 列可以展開） ------------------------------

/** 票上的例子：下一下來得快（judge1 0–1.45 秒、verifier1 1.45 秒、judge2 1.50–2.95 秒、verifier2 2.95 秒），
 * 稽核只記到秒（:01 :01 :02 :02），後端 build_live 推出的 t_ms 是 0、1447、1000、2447（seq 順序）。 */
function fastLive(judge: unknown[] = []) {
  const rows = [
    ['judge_ask_live_rep', 'judge', 1, 0, '2026-12-14T08:00:01Z', 1450],
    ['verifier_check_rep', 'verifier', 1, 1447, '2026-12-14T08:00:01Z', 3],
    ['judge_ask_live_rep', 'judge', 2, 1000, '2026-12-14T08:00:02Z', 1450],
    ['verifier_check_rep', 'verifier', 2, 2447, '2026-12-14T08:00:02Z', 3],
  ] as const
  return {
    ...liveCalls(0),
    started_at: '2026-12-14T07:59:59.550Z',
    calls: rows.map(([name, namespace, rep, t_ms, ts, ms], i) => ({
      seq: i + 1, ts, t_ms, kind: 'tool', name, namespace, ok: true, ms, arg_keys: [], rep, step_id: 'live_rep',
    })),
    judge,
  }
}

/** judge_calls.jsonl 裡這組的列（後端 judge_calls() 回的樣子）。 */
const liveJudge = (rep: number, cost_usd: number | null) => ({
  ts: `2026-12-14T08:00:0${rep}Z`, rep, model: 'google/gemini-decision-1-20261111', latency_ms: 1432.5, cost_usd,
  outcome: 'ok', error_type: null,
  answers: [
    { question_id: 'torso_swing', choice: 'none', probability: 0.91, judgeable: true },
    { question_id: 'elbow_drift', choice: null, probability: null, judgeable: false },
  ],
})

test('即時那組：下一下來得快時，時間軸照呼叫先後排（judge1、verifier1、judge2、verifier2），時間標約略值', async ({ page }) => {
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => route.fulfill({ json: fastLive() }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  const rows = page.locator('tr[data-row]')
  await expect(rows).toHaveCount(4)
  expect(await rows.evaluateAll((els) => els.map((e) => `${e.getAttribute('data-ns')}#${e.getAttribute('data-row')}`))).toEqual([
    'judge#1',
    'verifier#2',
    'judge#3',
    'verifier#4',
  ])
  await expect(rows.nth(0)).toContainText('第 1 下')
  await expect(rows.nth(1)).toContainText('第 1 下')
  await expect(rows.nth(2)).toContainText('第 2 下')
  // 時間欄是從只記到秒的稽核推的：前面加 ≈，說明也寫清楚
  await expect(rows.nth(1).locator('td').first()).toHaveText('≈ +1.4 s')
  await expect(rows.nth(2).locator('td').first()).toHaveText('≈ +1.0 s')
  await expect(page.getByTestId('timeline')).toContainText('約略值')
})

test('一般工作的時間軸照舊照開始時間排、時間不加 ≈', async ({ page }) => {
  const job = { ...fastLive(), job_id: JOB, session_id: 's_20261213134027_0e1e44f3' }
  await page.route('**/api/jobs/*/mcp/calls', (route) => route.fulfill({ json: job }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${JOB}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  const rows = page.locator('tr[data-row]')
  expect(await rows.evaluateAll((els) => els.map((e) => e.getAttribute('data-row')))).toEqual(['1', '3', '2', '4'])
  await expect(rows.nth(1).locator('td').first()).toHaveText('+1.0 s')
})

test('即時那組剛開（後端還沒有這組的列，回 404）：每 2 秒重讀，下一次讀到就出現呼叫（3 秒內）', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  // 用時間不用次數（開發模式的 StrictMode 一開頁會連讀兩次）：第一次讀起 1 秒內回 404，之後回一下（2 列）
  const seen = { n: 0, firstAt: 0 }
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => {
    seen.n += 1
    seen.firstAt ||= Date.now()
    if (Date.now() - seen.firstAt < 1000)
      return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'job not found' } } })
    return route.fulfill({ json: liveCalls(1) })
  })
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${SET}`)
  const log = page.getByTestId('agent-log')
  await expect(log).toContainText('這一組還沒有經 MCP 的呼叫')
  // 3 秒內畫面出現呼叫（不用按「再試一次」）
  await expect(page.locator('tr[data-row]')).toHaveCount(2, { timeout: 3000 })
  await expect(log).toHaveAttribute('data-state', 'ready')
  await expect(page.getByTestId('summary-mcp')).toContainText('2')
  await expect(log).not.toContainText('這一組還沒有經 MCP 的呼叫')
  await expect(page.getByTestId('auto-refresh')).toContainText('每 2 秒自動更新') // 讀到之後照舊每 2 秒更新
  expect(errors).toEqual([])
})

test('即時那組一直是 404：畫面寫明每 2 秒重讀；30 秒沒有新的就停，按「再試一次」再讀', async ({ page }) => {
  await page.clock.install()
  const seen = { n: 0 }
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => {
    seen.n += 1
    return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'job not found' } } })
  })
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('agent-log')).toContainText('這一組還沒有經 MCP 的呼叫')
  await expect(page.getByTestId('auto-refresh')).toContainText('每 2 秒自動更新')
  // 每 2 秒讀一次（假時鐘往前撥）
  const before = seen.n
  await page.clock.runFor(2100)
  await expect.poll(() => seen.n).toBeGreaterThan(before)
  // 30 秒都沒有新的：停止自動更新，之後不再讀
  for (let i = 0; i < 16 && (await page.getByTestId('auto-refresh').getAttribute('data-refresh')) === 'on'; i++) {
    const n = seen.n
    await page.clock.runFor(2100)
    await expect.poll(() => seen.n).toBeGreaterThan(n)
  }
  await expect(page.getByTestId('auto-refresh')).toHaveAttribute('data-refresh', 'idle')
  await expect(page.getByTestId('auto-refresh')).toContainText('30 秒沒有新的呼叫，已停止自動更新')
  const stopped = seen.n
  await page.clock.runFor(6000)
  expect(seen.n).toBe(stopped)
  // 「再試一次」：重讀，自動更新重新開始
  await page.getByRole('button', { name: '再試一次' }).click()
  await expect.poll(() => seen.n).toBeGreaterThan(stopped)
  await expect(page.getByTestId('auto-refresh')).toHaveAttribute('data-refresh', 'on')
})

test('一般工作的 404 照舊：顯示找不到，不自動重讀', async ({ page }) => {
  const seen = { n: 0 }
  await page.route('**/api/jobs/*/mcp/calls', (route) => {
    seen.n += 1
    return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'job not found' } } })
  })
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto('/agent-log/job_20261214080000_aaaaaaaa')
  await expect(page.getByTestId('agent-log')).toContainText('找不到這個工作。')
  const ready = seen.n
  await page.waitForTimeout(2500)
  expect(seen.n).toBe(ready)
  await expect(page.getByTestId('auto-refresh')).toHaveCount(0)
})

test('即時那組有決策模型的紀錄：Judge 的列可以展開看每題回答，花費照實顯示', async ({ page }, info) => {
  const judge = [liveJudge(1, 0.00012), liveJudge(2, 0.00024)]
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => route.fulfill({ json: fastLive(judge) }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  const rows = page.locator('tr[data-row]')
  const judge2 = rows.filter({ hasText: 'judge_ask_live_rep' }).filter({ hasText: '第 2 下' })
  await expect(judge2).toContainText('google/gemini-decision-1') // 模型欄
  await expect(judge2).toContainText('2 題答案')
  await judge2.getByRole('button', { name: '展開細節' }).click()
  const detail = page.locator(`tr[data-detail="${await judge2.getAttribute('data-row')}"]`)
  await expect(detail).toBeVisible()
  await expect(detail.locator('[data-answer]')).toHaveCount(2)
  await expect(detail.locator('[data-answer="torso_swing"]')).toContainText('none')
  await expect(detail.locator('[data-answer="torso_swing"]')).toContainText('0.91')
  await expect(detail).toContainText('google/gemini-decision-1-20261111')
  await expect(detail).toContainText('$0.00024')
  // Verifier 的列沒有決策模型的紀錄：不能展開
  await expect(rows.filter({ hasText: 'verifier_check_rep' }).getByRole('button', { name: '展開細節' })).toHaveCount(0)
  // 有花費的紀錄：摘要寫真實花費（兩下加起來）
  await expect(page.getByTestId('agent-log-summary')).toContainText('模型花費')
  await expect(page.getByTestId('agent-log-summary')).toContainText('$0.0004')
  await page.screenshot({ path: info.outputPath('agent-log-live-judge.png'), fullPage: true })
})

test('即時那組沒有決策模型的紀錄：照舊不寫花費、Judge 的列不能展開', async ({ page }) => {
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => route.fulfill({ json: fastLive() }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  await expect(page.locator('tr[data-row]')).toHaveCount(4)
  await expect(page.getByTestId('agent-log-summary')).not.toContainText('模型花費')
  await expect(page.getByRole('button', { name: '展開細節' })).toHaveCount(0)
})

// ---- ROY-795：模型逾時的那一下（judge_calls.jsonl 的 model 是 null）標成失敗 -----------------------------

const fixture = (f: string) =>
  JSON.parse(readFileSync(new URL(`../../../contracts/fixtures/mcp_calls/${f}`, import.meta.url), 'utf8'))

/** 寫入端記逾時那一下的樣子：沒拿到模型回應，model、cost 是 null，每題沒有選項、機率（raw_confidence 是 null）。 */
const timedOut = (j: { answers: Record<string, unknown>[] }) => ({
  ...j,
  model: null,
  cost_usd: null,
  outcome: 'timeout',
  error_type: 'TimeoutError',
  answers: j.answers.map((a) => ({ ...a, choice: null, probability: null, judgeable: false })),
})

test('一般工作：第 6 下模型逾時（沒有模型）：那一下的 Judge 列標失敗、失敗數 1，展開看得到 timeout', async ({ page }) => {
  const done = fixture('done.json')
  const json = {
    ...done,
    judge: done.judge.map((j: { rep: number; answers: Record<string, unknown>[] }) => (j.rep === 6 ? timedOut(j) : j)),
  }
  await page.route('**/api/jobs/*/mcp/calls', (route) => route.fulfill({ json }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${JOB}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  const rep6 = page.locator('tr[data-row]').filter({ hasText: 'judge_ask_rep' }).filter({ hasText: '第 6 下' })
  await expect(rep6).toHaveAttribute('data-failed', 'true')
  await expect(page.locator('tr[data-failed]')).toHaveCount(1)
  await expect(page.getByTestId('summary-failed')).toContainText('1')
  await expect(rep6).toContainText('timeout')
  await expect(page.locator('[data-flow-ns="judge"]')).toContainText('google/gemini-decision-1') // 別下的模型照舊
  await rep6.getByRole('button', { name: '展開細節' }).click()
  const detail = page.locator(`tr[data-detail="${await rep6.getAttribute('data-row')}"]`)
  await expect(detail).toContainText('timeout · TimeoutError')
  await expect(detail).not.toContainText('google/gemini-decision-1')
  // 題都問了、只是模型沒回：不寫「這個視角不問」，結果欄不寫「N 題答案」（ROY-795 第 1 輪 P1）。
  // done.json 是舊紀錄的樣子（沒有 question_ids，ROY-798）：照原本的寫法，逾時那一下當題都問了
  await expect(detail).not.toContainText('這個視角不問')
  await expect(detail).not.toContainText('不適用')
  await expect(detail.locator('[data-answer]')).toHaveCount(6)
  await expect(detail.locator('[data-answer]', { hasText: '沒拿到模型回應' })).toHaveCount(6)
  await expect(rep6).toContainText('timeout · 沒拿到模型回應')
  await expect(rep6).not.toContainText('題答案')
})

test('即時那組：第 2 下模型逾時（合約範例 live_timeout.json）：那一下的 Judge 列標失敗、失敗數 1；說明寫時間可能比上一列小', async ({ page }, info) => {
  const json = fixture('live_timeout.json')
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => route.fulfill({ json }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  const rows = page.locator('tr[data-row]')
  await expect(rows).toHaveCount(4)
  await expect(page.locator('tr[data-failed]')).toHaveCount(1)
  await expect(page.locator('tr[data-row="3"]')).toHaveAttribute('data-failed', 'true')
  await expect(page.locator('tr[data-row="3"]')).toContainText('第 2 下')
  await expect(page.getByTestId('summary-failed')).toContainText('1')
  await expect(page.getByTestId('timeline')).toContainText('稽核檔記下的結束先後')
  await expect(page.getByTestId('timeline')).toContainText('時間可能比上一列小')
  // 逾時那一下（seq 3）：有問的題只是模型沒回，不寫「3 題答案」（ROY-795 第 1 輪 P1）
  const rep2 = page.locator('tr[data-row="3"]')
  await expect(rep2).toContainText('timeout · 沒拿到模型回應')
  await expect(rep2).not.toContainText('題答案')
  await rep2.getByRole('button', { name: '展開細節' }).click()
  const detail = page.locator('tr[data-detail="3"]')
  await expect(detail).toContainText('timeout · TimeoutError')
  // 照 question_ids 分（ROY-798 P2-1）：有問的兩題寫「沒拿到模型回應」；這個視角本來就不問的 elbow_flare 寫「這個視角不問」
  await expect(detail.locator('[data-answer]', { hasText: '沒拿到模型回應' })).toHaveCount(2)
  for (const q of ['upper_arm_swing', 'torso_swing']) {
    await expect(detail.locator(`[data-answer="${q}"]`)).toContainText('沒拿到模型回應')
    await expect(detail.locator(`[data-answer="${q}"]`)).not.toContainText('這個視角不問')
    await expect(detail.locator(`[data-answer="${q}"]`)).not.toContainText('不適用')
  }
  await expect(detail.locator('[data-answer="elbow_flare"]')).toContainText('這個視角不問')
  await expect(detail.locator('[data-answer="elbow_flare"]')).not.toContainText('沒拿到模型回應')
  // 有回應的第 1 下（seq 1）：這個視角真的沒問的 elbow_flare 照舊寫「這個視角不問」；
  // 結果欄的題數照 question_ids（這一下只問 2 題），不算沒問的 elbow_flare（ROY-807）
  const rep1 = page.locator('tr[data-row="1"]')
  await expect(rep1).toContainText('2 題答案')
  await expect(rep1).not.toContainText('3 題答案')
  await rep1.getByRole('button', { name: '展開細節' }).click()
  const detail1 = page.locator('tr[data-detail="1"]')
  await expect(detail1.locator('[data-answer="elbow_flare"]')).toContainText('這個視角不問')
  await expect(detail1).not.toContainText('沒拿到模型回應')
  await page.screenshot({ path: info.outputPath('agent-log-live-timeout.png'), fullPage: true })
})

// ---- ROY-798：Judge 列照實寫原因（這個視角不問不算失敗、每題卡片照 question_ids 分）-------------------------

/** 寫入端在這一下沒有適合這個視角的題時寫的一列：沒問模型，model、cost 是 null，question_ids 是空的。 */
const viewNotSupported = (j: { answers: Record<string, unknown>[] }) => ({
  ...timedOut(j),
  latency_ms: 0,
  outcome: 'view_not_supported',
  error_type: null,
  question_ids: [],
})

test('一般工作：每一下都是「這個視角不問」：不算失敗、列是中性色，結果欄寫「這個視角不問模型」（ROY-798）', async ({ page }, info) => {
  const done = fixture('done.json')
  const json = { ...done, judge: done.judge.map(viewNotSupported) }
  await page.route('**/api/jobs/*/mcp/calls', (route) => route.fulfill({ json }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${JOB}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  // 摘要：失敗 0（綠），時間軸寫「這組 0 次失敗」
  await expect(page.getByTestId('summary-failed').locator('dd')).toHaveText('0')
  await expect(page.getByTestId('summary-failed').locator('dd')).toHaveClass(/gc-ok/)
  await expect(page.getByTestId('timeline')).toContainText('這組 0 次失敗')
  await expect(page.getByTestId('timeline')).not.toContainText(/這組 [1-9]\d* 次失敗/)
  // 8 列 Judge：不是失敗色，是中性色；結果欄只寫「這個視角不問模型」
  const judgeRows = page.locator('tr[data-row][data-ns="judge"]')
  await expect(judgeRows).toHaveCount(8)
  await expect(page.locator('tr[data-failed]')).toHaveCount(0)
  await expect(page.locator('tr[data-skipped]')).toHaveCount(8)
  await expect(judgeRows.locator('[data-tone="skip"]')).toHaveCount(8)
  await expect(judgeRows.locator('[data-tone="fail"]')).toHaveCount(0)
  for (const cls of await judgeRows.evaluateAll((els) => els.map((e) => e.className))) expect(cls).not.toContain('status-fix-bg')
  await expect(judgeRows.filter({ hasText: '這個視角不問模型' })).toHaveCount(8)
  await expect(page.getByTestId('timeline')).not.toContainText('題答案')
  await expect(page.getByTestId('timeline')).not.toContainText('沒拿到模型回應')
  await expect(page.getByTestId('legend-skip')).toHaveText('這個視角不問（不算失敗）')
  // 展開第 6 下：outcome 照實寫 view_not_supported；每題都寫「這個視角不問」
  const rep6 = judgeRows.filter({ hasText: '第 6 下' })
  await rep6.getByRole('button', { name: '展開細節' }).click()
  const detail = page.locator(`tr[data-detail="${await rep6.getAttribute('data-row')}"]`)
  await expect(detail).toContainText('view_not_supported')
  await expect(detail.locator('[data-answer]')).toHaveCount(6)
  await expect(detail.locator('[data-answer]', { hasText: '這個視角不問' })).toHaveCount(6)
  await expect(detail).not.toContainText('沒拿到模型回應')
  await page.screenshot({ path: info.outputPath('agent-log-view-not-supported.png'), fullPage: true })
})

test('即時那組：每一下都是「這個視角不問」：失敗數 0、列不是失敗色（ROY-798）', async ({ page }) => {
  const judge = [viewNotSupported(liveJudge(1, null)), viewNotSupported(liveJudge(2, null))]
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => route.fulfill({ json: fastLive(judge) }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  await expect(page.getByTestId('summary-failed').locator('dd')).toHaveText('0')
  await expect(page.getByTestId('timeline')).toContainText('這組 0 次失敗')
  await expect(page.locator('tr[data-failed]')).toHaveCount(0)
  await expect(page.locator('tr[data-skipped]')).toHaveCount(2)
  await expect(page.locator('tr[data-row][data-ns="judge"]').filter({ hasText: '這個視角不問模型' })).toHaveCount(2)
})

/** 後端 judge_ask_live_rep 碰到空題庫時寫的一列（徒手三個動作，ROY-785 PR5a）：沒問模型，model、cost 是 null，question_ids、answers 都是空的。 */
const noQuestions = (j: Record<string, unknown>) => ({
  ...j,
  model: null,
  cost_usd: null,
  latency_ms: 0,
  outcome: 'no_questions',
  error_type: null,
  answers: [],
  question_ids: [],
})

test('即時那組：每一下都是「這個動作沒有題庫」（no_questions）：不算失敗、列是中性色，結果欄寫「這個動作沒有題庫，沒問模型」（ROY-785 PR5b）', async ({ page }, info) => {
  const judge = [noQuestions(liveJudge(1, null)), noQuestions(liveJudge(2, null))]
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => route.fulfill({ json: fastLive(judge) }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  // 摘要：失敗 0（綠），時間軸寫「這組 0 次失敗」
  await expect(page.getByTestId('summary-failed').locator('dd')).toHaveText('0')
  await expect(page.getByTestId('summary-failed').locator('dd')).toHaveClass(/gc-ok/)
  await expect(page.getByTestId('timeline')).toContainText('這組 0 次失敗')
  // 兩列 Judge：中性色、不是失敗色；結果欄只寫那一句，不寫「沒拿到模型回應」「N 題答案」
  const judgeRows = page.locator('tr[data-row][data-ns="judge"]')
  await expect(judgeRows).toHaveCount(2)
  await expect(page.locator('tr[data-failed]')).toHaveCount(0)
  await expect(page.locator('tr[data-skipped]')).toHaveCount(2)
  await expect(judgeRows.locator('[data-tone="skip"]')).toHaveCount(2)
  for (const cls of await judgeRows.evaluateAll((els) => els.map((e) => e.className))) expect(cls).not.toContain('status-fix-bg')
  await expect(judgeRows.filter({ hasText: '這個動作沒有題庫，沒問模型' })).toHaveCount(2)
  await expect(page.getByTestId('timeline')).not.toContainText('沒拿到模型回應')
  await expect(page.getByTestId('timeline')).not.toContainText('題答案')
  await expect(page.getByTestId('timeline')).not.toContainText('這個視角不問')
  await expect(page.getByTestId('legend-no-bank')).toHaveText('這個動作沒有題庫（不算失敗）')
  await expect(page.getByTestId('legend-skip')).toHaveCount(0)
  // 展開第 1 下：outcome 照實寫 no_questions（中性色）；沒有空的答案格，寫那一句
  await page.locator('tr[data-row="1"]').getByRole('button', { name: '展開細節' }).click()
  const detail = page.locator('tr[data-detail="1"]')
  await expect(detail).toContainText('no_questions')
  await expect(detail.getByText('no_questions')).toHaveClass(/gc-status-unknown/)
  await expect(detail.locator('[data-answer]')).toHaveCount(0)
  await expect(detail.getByTestId('judge-no-bank')).toHaveText('這個動作沒有題庫，沒問模型')
  await page.screenshot({ path: info.outputPath('agent-log-no-questions.png'), fullPage: true })
})

test('模型有回、但有問的題沒有機率（model 有值的 bad_response）：卡片寫「有問，沒有機率」，不寫「這個視角不問」（ROY-798 P2-2）', async ({ page }) => {
  // torso_swing 有答（0.91）；elbow_drift 有問（在 question_ids）但模型回得不合格，沒有機率
  const judge = [{ ...liveJudge(1, 0.00012), outcome: 'bad_response', question_ids: ['torso_swing', 'elbow_drift'] }]
  await page.route(`**/api/jobs/${SET}/mcp/calls`, (route) => route.fulfill({ json: fastLive(judge) }))
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  await page.goto(`/agent-log/${SET}`)
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  const rep1 = page.locator('tr[data-row="1"]')
  await expect(rep1).toHaveAttribute('data-failed', 'true') // bad_response 照樣算失敗
  await rep1.getByRole('button', { name: '展開細節' }).click()
  const detail = page.locator('tr[data-detail="1"]')
  await expect(detail.locator('[data-answer="torso_swing"]')).toContainText('0.91')
  await expect(detail.locator('[data-answer="elbow_drift"]')).toContainText('有問，沒有機率')
  await expect(detail).not.toContainText('這個視角不問')
  await expect(detail).not.toContainText('沒拿到模型回應')
})

// ---- 不屬於任何工作的呼叫（ROY-789）：/agent-log/other，稽核 job_id 是 null 的最近幾列 ------------------

/** 後端 build_other 的樣子：最新的在前（seq 1 是最新的），t_ms、step_id 是 null，參數只有鍵名。 */
function otherCalls(calls: { ts: string; name: string; namespace: string; ok?: boolean; arg_keys: string[]; rep?: number | null }[]) {
  return {
    job_id: 'other', session_id: 'other', exercise: null, started_at: null, total_ms: null, reps_counted: null,
    namespaces: SEVEN, stages: [], judge: [], llm: [], verifier: null,
    calls: calls.map((c, i) => ({ seq: i + 1, t_ms: null, kind: 'tool', ok: true, ms: 8.4, rep: null, step_id: null, ...c })),
  }
}

test.describe('不屬於任何工作的呼叫（台北時間）', () => {
  test.use({ timezoneId: 'Asia/Taipei' })

  test('標題寫不屬於任何分析；本地時間、最新的在上面、參數只有鍵名；沒有花費、幾下、全程、流程圖，不自動更新', async ({ page }, info) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    await page.clock.setFixedTime(new Date('2026-12-14T09:00:00Z')) // 台北 12/14 17:00
    const reads: string[] = []
    await page.route('**/api/jobs/other/mcp/calls', (route) => {
      reads.push(route.request().url())
      return route.fulfill({
        json: otherCalls([
          { ts: '2026-12-14T08:00:05Z', name: 'profile_save', namespace: 'profile', arg_keys: ['profile', 'user_id'] },
          { ts: '2026-12-14T03:12:09Z', name: 'verifier_check_rep', namespace: 'verifier', ok: false, arg_keys: ['exercise', 'rep_row'], rep: 3 },
          { ts: '2026-12-13T13:20:44Z', name: 'profile_save', namespace: 'profile', arg_keys: ['profile', 'user_id'] },
        ]),
      })
    })
    await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
    await page.goto('/agent-log/other')
    await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('其他 MCP 呼叫（不屬於任何分析）')

    const rows = page.locator('tr[data-row]')
    await expect(rows).toHaveCount(3)
    // 時間是台北的本地時間；不是今天的列寫日期。不寫從第一列起算的秒數
    await expect(rows.nth(0)).toContainText('16:00:05')
    await expect(rows.nth(0)).toContainText('profile_save')
    await expect(rows.nth(0).locator('[data-arg-keys]')).toHaveText('profile, user_id')
    await expect(rows.nth(1)).toContainText('11:12:09')
    await expect(rows.nth(1)).toHaveAttribute('data-failed', 'true')
    await expect(rows.nth(2)).toContainText('12/13 21:20:44')
    await expect(page.getByTestId('timeline')).not.toContainText(/\+\d+\.\d s/)
    await expect(page.getByRole('columnheader', { name: '參數鍵名' })).toBeVisible()
    await expect(page.getByRole('button', { name: '展開細節' })).toHaveCount(0) // 沒有決策模型的紀錄可展開

    // 只有 MCP 次數與失敗數；沒有花費、幾下、全程；沒有流程圖、Verifier 區塊、自動更新
    await expect(page.getByTestId('summary-mcp')).toContainText('3')
    await expect(page.getByTestId('summary-failed')).toContainText('1')
    await expect(page.getByTestId('agent-log-summary').locator('dd')).toHaveCount(2)
    for (const word of ['模型花費', '全程']) await expect(page.getByTestId('agent-log')).not.toContainText(word)
    await expect(page.getByTestId('flow')).toHaveCount(0)
    await expect(page.getByTestId('verifier')).toHaveCount(0)
    await expect(page.getByTestId('auto-refresh')).toHaveCount(0)
    await page.screenshot({ path: info.outputPath('agent-log-other.png'), fullPage: true })

    const ready = reads.length
    await page.waitForTimeout(2500)
    expect(reads.length).toBe(ready)
    expect(errors).toEqual([])
  })
})

test('不屬於任何工作的呼叫：沒有任何一列時顯示空狀態，不是錯誤', async ({ page }) => {
  await page.route('**/api/jobs/other/mcp/calls', (route) => route.fulfill({ json: otherCalls([]) }))
  await page.goto('/agent-log/other')
  await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Other MCP calls (not part of an analysis)')
  await expect(page.getByTestId('other-empty')).toContainText('No MCP calls outside an analysis yet')
  await expect(page.locator('tr[data-row]')).toHaveCount(0)
  await expect(page.getByTestId('summary-mcp')).toContainText('0')
})
