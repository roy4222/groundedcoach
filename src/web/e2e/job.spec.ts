/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { ensureAssets, type Assets } from './assets/make.ts'

// 分析中畫面（mock）：步驟清單照 job 回應畫。
// - 「範例檔」測試：GET /api/jobs/{id} 直接回 contracts/fixtures/job/ 的範例檔，畫面上的列數、毫秒逐一跟同一份檔比對。
// - 「mock」測試：打 C1c 的 mock（Worker），工作照 job_id 裡的起始時間推算進度；failed、unreachable 用 mock 的情境。

type Stage = {
  id: string
  name: { en: string; zh?: string }
  state: string
  ms: number | null
  progress: { current: number; total: number } | null
  tool_calls: { name: string; ms: number }[]
}
type Job = { job_id: string; state: string; total_ms: number | null; session_id: string | null; stages: Stage[] }

const FIXTURES = join(import.meta.dirname, '../../../contracts/fixtures/job')
const fixture = (name: string): Job => JSON.parse(readFileSync(join(FIXTURES, `${name}.json`), 'utf8'))
const queued = fixture('queued')
const running = fixture('running_judge')
const done = fixture('done')
const failed = fixture('failed')

/** 畫面的毫秒格式：沒量到是 TBD。 */
const msText = (ms: number | null) => (ms === null ? 'TBD' : `${Math.round(ms)} ms`)

const log = (page: Page) => page.getByTestId('progress-log')
const rows = (page: Page) => log(page).locator(':scope > li')
const row = (page: Page, id: string) => log(page).locator(`:scope > li[data-stage="${id}"]`)

/** 畫面上的每一列：步驟 id、名字、狀態、毫秒。 */
async function readRows(page: Page) {
  return rows(page).evaluateAll((lis) =>
    lis.map((li) => ({
      id: li.getAttribute('data-stage'),
      state: li.getAttribute('data-state'),
      name: li.querySelector('[data-testid=stage-name]')?.textContent,
      ms: li.querySelector('[data-testid=stage-ms]')?.textContent,
    })),
  )
}

/** 每個 job 回應的列，畫面應該長這樣。 */
function expectedRows(job: Job, lang: 'en' | 'zh' = 'en') {
  return job.stages.map((s) => ({
    id: s.id,
    state: s.state,
    name: (lang === 'zh' ? s.name.zh : undefined) ?? s.name.en,
    ms: msText(s.ms),
  }))
}

/** 記下所有網址變化（分析畫面還沒做，轉過去後外殼會再導回首頁；只看有沒有轉到那個網址）。 */
function trackUrls(page: Page): string[] {
  const urls: string[] = []
  page.on('framenavigated', (f) => {
    if (f === page.mainFrame()) urls.push(new URL(f.url()).pathname)
  })
  return urls
}

type Trace = {
  /** 每次畫面變化時的完成標記數（只記有變的） */
  markers: number[]
  /** 進度字（第幾下／共幾下） */
  progress: string[]
  /** 有沒有出現過錯誤 */
  error: boolean
  /** 工作變成 done 那一刻（轉頁前）的每列狀態、毫秒字、完成標記數與總計 */
  allDone: { states: (string | null)[]; ms: (string | null)[]; markers: number; total: string | null } | null
}

/** 在頁面裡用 MutationObserver 記下每次畫面變化（輪詢很快、完成後馬上轉頁，從測試端輪詢會漏）。 */
async function installTrace(page: Page) {
  await page.addInitScript(() => {
    const trace: Trace = { markers: [], progress: [], error: false, allDone: null }
    ;(window as unknown as { __trace: Trace }).__trace = trace
    new MutationObserver(() => {
      const lis = [...document.querySelectorAll('[data-testid=progress-log] > li')]
      if (lis.length === 0) return
      const n = document.querySelectorAll('[data-done-marker]').length
      if (trace.markers.at(-1) !== n) trace.markers.push(n)
      const p = document.querySelector('[data-testid=stage-progress] span')?.textContent
      if (p && trace.progress.at(-1) !== p) trace.progress.push(p)
      if (document.querySelector('[data-testid=job-error]')) trace.error = true
      if (document.querySelector('[data-testid=job-state][data-state=done]') && !trace.allDone)
        trace.allDone = {
          states: lis.map((li) => li.getAttribute('data-state')),
          ms: lis.map((li) => li.querySelector('[data-testid=stage-ms]')?.textContent ?? null),
          markers: n,
          total: document.querySelector('[data-testid=total-ms]')?.textContent ?? null,
        }
    }).observe(document, { subtree: true, childList: true, characterData: true, attributes: true })
  })
  return () => page.evaluate(() => (window as unknown as { __trace: Trace }).__trace)
}

/** GET /api/jobs/{id} 回範例檔；回哪一份由 phase 決定（測試自己切）。 */
async function serveFixtures(page: Page, jobId: string) {
  const state = { phase: queued as Job, polls: 0 }
  await page.route(`**/api/jobs/${jobId}`, (route) => {
    state.polls++
    return route.fulfill({ json: { ...state.phase, job_id: jobId } })
  })
  return state
}

let assets: Assets
test.beforeAll(async ({ browser }) => {
  assets = await ensureAssets(browser)
})

/** 用 mock 建一個工作（跟上傳頁同一支 API），回 job_id。 */
async function createMockJob(page: Page, scenario?: string): Promise<string> {
  const res = await page.request.post(`/api/jobs${scenario ? `?scenario=${scenario}` : ''}`, {
    multipart: {
      video: { name: 'pattern-5s.webm', mimeType: 'video/webm', buffer: readFileSync(assets.ok) },
      exercise: 'bicep_curl',
      user_id: 'e2e_user',
    },
  })
  expect(res.status()).toBe(202)
  return ((await res.json()) as { job_id: string }).job_id
}

test('範例檔：列數與毫秒等於 job 回應；點開看得到每次 MCP 呼叫；決策模型顯示第幾下／共幾下；完成後轉到分析畫面', async ({
  page,
}, testInfo) => {
  const urls = trackUrls(page)
  const trace = await installTrace(page)
  const jobId = 'job-demo-0001'
  const serve = await serveFixtures(page, jobId)
  await page.goto(`/job/${jobId}`)

  // 排隊：每一列都還沒量到 → TBD，沒有完成標記
  await expect(page.getByTestId('job-state')).toHaveAttribute('data-state', 'queued')
  await expect(rows(page)).toHaveCount(queued.stages.length)
  expect(await readRows(page)).toEqual(expectedRows(queued))
  await expect(page.locator('[data-done-marker]')).toHaveCount(0)
  await expect(page.getByTestId('total-ms')).toContainText('TBD')

  // 跑到決策模型：完成的步驟各一個完成標記，毫秒逐列等於範例檔
  serve.phase = running
  await expect(page.getByTestId('job-state')).toHaveAttribute('data-state', 'running')
  await expect(rows(page)).toHaveCount(running.stages.length)
  expect(await readRows(page)).toEqual(expectedRows(running))
  const doneCount = running.stages.filter((s) => s.state === 'done').length
  await expect(page.locator('[data-done-marker]')).toHaveCount(doneCount)

  // 決策模型：第幾下／共幾下（照回應的 progress）
  const judge = running.stages.find((s) => s.progress)!
  await expect(row(page, judge.id).getByTestId('stage-progress')).toHaveText(
    `${judge.progress!.current} of ${judge.progress!.total}`,
  )
  await expect(row(page, judge.id).getByRole('progressbar')).toHaveAttribute('value', String(judge.progress!.current))

  // 點開一步：每次 MCP 呼叫的名字與毫秒
  for (const s of running.stages.filter((x) => x.tool_calls.length > 0)) {
    await row(page, s.id).getByRole('button', { expanded: false }).click()
    const calls = row(page, s.id).getByTestId('tool-calls').locator(':scope > li')
    await expect(calls).toHaveCount(s.tool_calls.length)
    await expect(calls.getByTestId('call-name')).toHaveText(s.tool_calls.map((c) => c.name))
    await expect(calls.getByTestId('call-ms')).toHaveText(s.tool_calls.map((c) => msText(c.ms)))
  }
  // 沒有呼叫的步驟沒有展開鈕
  await expect(row(page, 'count').getByRole('button')).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('job-running.png'), fullPage: true })
  expect(serve.polls).toBeGreaterThan(1)

  // 全部完成（轉頁前那一刻的畫面）：每列狀態、毫秒等於範例檔；done 的站各一個完成標記（skipped 的沒有），然後轉到分析畫面
  serve.phase = done
  await expect.poll(() => urls).toContain(`/report/${done.session_id}`)
  const { allDone, markers } = await trace()
  expect(allDone?.states).toEqual(done.stages.map((s) => s.state))
  expect(allDone?.ms).toEqual(done.stages.map((s) => msText(s.ms)))
  expect(allDone?.markers).toBe(done.stages.filter((s) => s.state === 'done').length)
  expect(allDone?.total).toContain(msText(done.total_ms))
  console.log(
    `[範例檔] done.json ${done.stages.length} 列（${done.stages.map((s) => s.state).join('、')}），畫面毫秒：${allDone?.ms.join('、')}；完成標記：${markers.join('→')}`,
  )
})

test('範例檔（中文）：步驟名照回應的 name.zh，沒有 zh 的顯示英文名', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  const serve = await serveFixtures(page, 'job-demo-0001')
  serve.phase = running
  await page.goto('/job/job-demo-0001')
  await expect(rows(page)).toHaveCount(running.stages.length)
  expect(await readRows(page)).toEqual(expectedRows(running, 'zh'))
  expect(running.stages.some((s) => s.name.zh === undefined)).toBe(true)
  const judge = running.stages.find((s) => s.progress)!
  await expect(row(page, judge.id).getByTestId('stage-progress')).toHaveText(
    `第 ${judge.progress!.current}／共 ${judge.progress!.total}`,
  )
})

test('範例檔 failed：顯示哪一步失敗、原因（逾時）、重試鈕；毫秒等於範例檔', async ({ page }) => {
  const serve = await serveFixtures(page, 'job-demo-0001')
  serve.phase = failed
  await page.goto('/job/job-demo-0001')
  const panel = page.getByTestId('job-failed')
  const stage = failed.stages.find((s) => s.state === 'failed')!
  await expect(panel.getByTestId('failed-step')).toHaveText(`Failed at: ${stage.name.en}`)
  await expect(panel.getByTestId('failed-reason')).toHaveText(/^Reason: Timed out — /)
  expect(await readRows(page)).toEqual(expectedRows(failed))
  await expect(row(page, stage.id).getByTestId('stage-state')).toHaveText('Timed out')
  await expect(page.getByTestId('total-ms')).toContainText(msText(failed.total_ms))
})

test('mock：每完成一步多一個完成標記，全程沒有錯誤，完成後轉到分析畫面', async ({ page }) => {
  const trace = await installTrace(page)
  const urls = trackUrls(page)
  const jobId = await createMockJob(page)
  await page.goto(`/job/${jobId}`)
  await expect(rows(page)).toHaveCount(done.stages.length)
  await expect.poll(() => urls, { timeout: 20_000 }).toContain(`/report/${done.session_id}`)

  const { markers, progress, error, allDone } = await trace()
  expect(error, '正常情境不能出現錯誤').toBe(false)
  // 最後的完成標記數＝工作 done 那一刻狀態是 done 的列數（skipped 的沒有標記）
  expect(allDone?.markers).toBe(allDone?.states.filter((s) => s === 'done').length)
  expect(markers.at(-1)).toBe(allDone?.markers)
  expect(markers, '完成標記只增不減').toEqual([...markers].sort((a, b) => a - b))
  // mock 約 10 秒跑完全部步驟、每秒輪詢一次：照它的時間表至少看得到 4 種完成數（例：2→5→6→10）
  expect(new Set(markers).size, '一步一步變多，不是一次全亮').toBeGreaterThanOrEqual(4)
  expect(progress.some((p) => /^\d+ of 6$/.test(p)), `決策模型的進度：${progress.join('、')}`).toBe(true)
  console.log(`[mock] 完成標記：${markers.join('→')}；決策模型進度：${progress.join('、')}；出現錯誤：${error}`)
})

test('mock failed 情境：顯示哪一步失敗、原因、重試鈕；按重試回上傳頁', async ({ page }, testInfo) => {
  const jobId = await createMockJob(page, 'failed')
  await page.goto(`/job/${jobId}`)
  const panel = page.getByTestId('job-failed')
  await expect(panel).toBeVisible({ timeout: 15_000 })
  await expect(panel.getByTestId('failed-step')).toHaveText('Failed at: Pose')
  await expect(panel.getByTestId('failed-reason')).toContainText('Timed out')
  await expect(row(page, 'pose').getByTestId('stage-state')).toHaveText('Timed out')
  await expect(page.locator('[data-spinner=true]')).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('job-failed.png'), fullPage: true })
  await panel.getByRole('button', { name: 'Try again' }).click()
  await expect(page).toHaveURL(/\/upload$/)
})

test('失敗後重試：回上傳頁時同一支影片已經選好（clipStore），再送一次就成功', async ({ page }) => {
  // 第一次上傳走 mock 的 failed 情境，之後正常
  let failNext = true
  await page.route(
    (url) => url.pathname === '/api/jobs',
    (route) => {
      const url = new URL(route.request().url())
      if (failNext) url.searchParams.set('scenario', 'failed')
      failNext = false
      return route.continue({ url: url.toString() })
    },
  )
  await page.goto('/upload')
  await page.locator('input[type=file]').setInputFiles(assets.ok)
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'Upload and analyze' }).click()
  await expect(page).toHaveURL(/\/job\/mock-[0-9a-z]+-failed$/)
  await expect(page.getByTestId('job-failed')).toBeVisible({ timeout: 15_000 })

  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page).toHaveURL(/\/upload$/)
  await expect(page.getByTestId('picked')).toContainText('Using the video already in this browser')
  await expect(page.getByTestId('picked')).toContainText('pattern-5s.webm')
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'Upload and analyze' }).click()
  await expect(page).toHaveURL(/\/job\/mock-[0-9a-z]+$/)
})

test('mock unreachable 情境：10 秒內顯示連線錯誤，不會無限轉圈；重新連線後恢復', async ({ page }, testInfo) => {
  const jobId = await createMockJob(page)
  const offline = (url: URL) => url.pathname === `/api/jobs/${jobId}`
  await page.route(offline, (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('scenario', 'unreachable')
    return route.continue({ url: url.toString() })
  })
  const started = Date.now()
  await page.goto(`/job/${jobId}`)
  await expect(page.getByTestId('job-error')).toContainText("Can't reach the server", { timeout: 10_000 })
  const elapsed = Date.now() - started
  expect(elapsed).toBeLessThan(10_000)
  await expect(page.getByTestId('connecting')).toBeHidden()
  await expect(page.locator('.animate-spin')).toHaveCount(0)
  const shown = (await page.getByTestId('job-error').innerText()).replace(/\s+/g, ' ')
  console.log(`[unreachable] 開頁後 ${elapsed} ms 顯示：${shown}；轉圈圖示：0`)
  await page.screenshot({ path: testInfo.outputPath('job-unreachable.png'), fullPage: true })

  // 後端回來了：按重新連線，錯誤消失、步驟清單出現
  await page.unroute(offline)
  await page.getByRole('button', { name: 'Reconnect' }).click()
  await expect(page.getByTestId('job-error')).toBeHidden()
  await expect(rows(page)).toHaveCount(done.stages.length)
})

test('網路斷線（請求失敗）：10 秒內顯示連線錯誤；網路恢復後自動接上', async ({ page }) => {
  const jobId = await createMockJob(page)
  const offline = (url: URL) => url.pathname === `/api/jobs/${jobId}`
  await page.route(offline, (route) => route.abort('internetdisconnected'))
  await page.goto(`/job/${jobId}`)
  await expect(page.getByTestId('job-error')).toContainText("Can't reach the server", { timeout: 10_000 })
  await expect(page.locator('.animate-spin')).toHaveCount(0)
  await page.unroute(offline)
  await expect(page.getByTestId('job-error')).toBeHidden()
  await expect(rows(page)).toHaveCount(done.stages.length)
})

test('還在分析中時回上傳頁：不預選同一支影片（免得傳兩次），給看進度的連結', async ({ page }) => {
  await page.goto('/upload')
  await page.locator('input[type=file]').setInputFiles(assets.ok)
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'Upload and analyze' }).click()
  await expect(page).toHaveURL(/\/job\/mock-[0-9a-z]+$/)
  const jobPath = new URL(page.url()).pathname
  await expect(page.getByTestId('job-state')).toHaveAttribute('data-state', /queued|running/)

  await page.goBack()
  await expect(page).toHaveURL(/\/upload$/)
  await expect(page.getByTestId('picked')).toBeHidden()
  const link = page.getByTestId('running-job').getByRole('link', { name: 'See progress' })
  await expect(link).toHaveAttribute('href', jobPath)
  await link.click()
  await expect(page).toHaveURL(new RegExp(`${jobPath}$`))
})
