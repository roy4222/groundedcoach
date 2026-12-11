import { expect, test, type Page } from '@playwright/test'

// 頁面內錄完先用預設休息秒數；這組分析完，倒數改成 /api/sessions/{id}/rest 的建議秒數並顯示理由（mock）。
// 起點維持錄完那刻：分析與問建議的時間都算在休息裡。
// 上傳頁、分析中頁是別張票的畫面（還沒在這支分支）：這裡照它們會做的事，直接 POST /api/jobs，
// 再用外殼的 pollJob 輪詢（工作 done 時發 job_done，和分析中頁的 useJob 同一個函式）。
// 要跑在 dev server 上（playwright.config 的 webServer）：/src/... 網址才會對到 app 用的同一個模組。

test.use({
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
  permissions: ['camera'],
})

type Advice = { seconds: number; reason: { en: string; zh: string } }

/** 目錄裡彎舉的新手秒數（從 mock 的 /api/exercises 讀，不寫死；隨機 userId → 背景是新手）。 */
async function curlBeginnerRest(page: Page): Promise<number> {
  const res = await page.request.get('/api/exercises')
  const catalog = (await res.json()) as { exercises: { id: string; rest_sec_by_level: Record<string, number> | null }[] }
  return catalog.exercises.find((e) => e.id === 'bicep_curl')!.rest_sec_by_level!.beginner!
}

function watchErrors(page: Page) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  return errors
}

/** 記下錄完（set_end）與分析結束（job_done）的時間和內容（訂閱 app 用的同一個事件模組）。 */
async function watchEvents(page: Page) {
  await page.evaluate(async () => {
    const w = globalThis as unknown as Record<string, any>
    const url = '/src/lib/events.ts'
    const events = await import(/* @vite-ignore */ url)
    w.__setEndAt = null
    w.__jobDone = null
    events.on('set_end', () => (w.__setEndAt = Date.now()))
    events.on('job_done', (payload: unknown) => (w.__jobDone = { ...(payload as object), at: Date.now() }))
  })
}

/** 把錄好的這組送去分析，並像分析中頁一樣輪詢到結束；回傳 job_id。 */
async function analyzeSet(page: Page): Promise<string> {
  return page.evaluate(async () => {
    const w = globalThis as unknown as Record<string, any>
    const url = '/src/lib/api/useJob.ts'
    const jobs = await import(/* @vite-ignore */ url)
    const form = new w.FormData()
    form.append('video', new w.Blob(['set'], { type: 'video/webm' }), 'set.webm')
    form.append('exercise', 'bicep_curl')
    const res = await w.fetch('/api/jobs', { method: 'POST', body: form })
    const { job_id } = (await res.json()) as { job_id: string }
    jobs.pollJob(job_id, () => {})
    return job_id
  })
}

const remaining = (page: Page) => page.getByTestId('rest-remaining')
const reason = (page: Page) => page.getByTestId('rest-reason')

test('頁面內錄一組：倒數先標預設值；分析完成後換成 /rest 的建議秒數並顯示理由，起點仍是錄完那刻', async ({ page }, testInfo) => {
  test.setTimeout(60_000)
  const errors = watchErrors(page)
  const defaultSec = await curlBeginnerRest(page)

  await page.goto('/capture?exercise=bicep_curl')
  await watchEvents(page)
  await page.getByRole('button', { name: 'Record' }).click()
  await expect(page.getByTestId('recording')).toBeVisible({ timeout: 5000 })
  await page.waitForTimeout(1000)
  await page.getByRole('button', { name: 'Stop' }).click()

  // 改前：錄完自動開始，用預設秒數，標「預設值」
  await expect(page.getByTestId('rest-timer')).toHaveAttribute('data-phase', 'running')
  await expect(reason(page)).toHaveAttribute('data-source', 'default')
  await expect(reason(page)).toHaveAttribute('data-sec', String(defaultSec))
  await expect(reason(page)).toContainText('Default')
  const shownBefore = Number(await remaining(page).getAttribute('data-sec'))
  expect(shownBefore).toBeLessThanOrEqual(defaultSec)
  expect(shownBefore).toBeGreaterThanOrEqual(defaultSec - 3)
  await expect(page.getByTestId('take-preview')).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('rest-retarget-before.png') })

  // 這組送去分析（mock 工作約 10 秒跑完）
  const jobId = await analyzeSet(page)
  await expect(reason(page)).toHaveAttribute('data-source', 'advice', { timeout: 25_000 })

  // 改後：秒數換成 /rest 回的值，面板顯示後端給的理由、「預設值」標籤拿掉
  const { setEndAt, jobDone } = (await page.evaluate(() => {
    const w = globalThis as unknown as Record<string, any>
    return { setEndAt: w.__setEndAt, jobDone: w.__jobDone }
  })) as { setEndAt: number; jobDone: { jobId: string; state: string; sessionId: string; at: number } }
  expect(jobDone).toMatchObject({ jobId, state: 'done' })
  const advice = (await (await page.request.get(`/api/sessions/${jobDone.sessionId}/rest`)).json()) as Advice
  expect(advice.seconds).not.toBe(defaultSec) // 範例檔的建議和預設不同，才看得出換了
  await expect(reason(page)).toHaveAttribute('data-sec', String(advice.seconds))
  await expect(reason(page)).toHaveText(advice.reason.en)
  await expect(reason(page)).not.toContainText('Default')
  await expect(page.getByTestId('rest-timer')).toHaveAttribute('data-phase', 'running')

  // 起點維持錄完那刻：剩下 ≈ 建議秒數 − 從錄完到現在（分析和問建議的時間都扣掉，不是從分析完才重新算）
  const { shownAfter, pageNow } = await page.evaluate(() => {
    const doc = (globalThis as unknown as Record<string, any>).document
    return { shownAfter: Number(doc.querySelector('[data-testid="rest-remaining"]').getAttribute('data-sec')), pageNow: Date.now() }
  })
  const analysisSec = (jobDone.at - setEndAt) / 1000
  expect(analysisSec).toBeGreaterThan(3) // 分析真的花了時間，起點錯了看得出來
  expect(Math.abs(shownAfter - (advice.seconds - (pageNow - setEndAt) / 1000))).toBeLessThanOrEqual(1.5)
  await page.screenshot({ path: testInfo.outputPath('rest-retarget-after.png') })

  expect(errors).toEqual([])
})
