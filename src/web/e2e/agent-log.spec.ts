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

test('報告頁「細節」的 MCP 小表連到流程紀錄（mock）', async ({ page }) => {
  const clip = await testVideo(page, series.duration_sec)
  await serveVideo(page, clip)
  await page.goto(`/report/${SESSION_ID}`)
  await expect(page.getByTestId('analysis')).toBeVisible()
  await page.getByTestId('details').locator('summary').click()
  const link = page.getByTestId('agent-log-link')
  await expect(link).toBeVisible()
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
