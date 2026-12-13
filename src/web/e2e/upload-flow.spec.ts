import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page, type Request } from '@playwright/test'
import { ensureAssets, type Assets } from './assets/make.ts'

// 上傳流程（ROY-763，mock）：先選動作 → 選檔就開始（已同意時）→ 同一頁看每一步 → 好了自動開報告。
// 驗收的 4 條各一支；「拿掉自動開始時沒有上傳請求」的先紅後綠就是第 1 支（沒按任何鈕，只選檔，就要有 POST）。
// 截圖存在 test-results/（桌面 1440×900、手機 390×844）。

const FIXTURES = join(import.meta.dirname, '../../../contracts/fixtures')
const done = JSON.parse(readFileSync(join(FIXTURES, 'job/done.json'), 'utf8')) as { session_id: string; stages: { id: string }[] }
const failed = JSON.parse(readFileSync(join(FIXTURES, 'job/failed.json'), 'utf8')) as { stages: { id: string; state: string }[] }

let assets: Assets
test.beforeAll(async ({ browser }) => {
  assets = await ensureAssets(browser)
})

const isUpload = (url: URL) => url.pathname === '/api/jobs'
const isJob = (url: URL) => /^\/api\/jobs\/mock-[0-9a-z]+(-failed)?$/.test(url.pathname)

function trackUploads(page: Page): Request[] {
  const posts: Request[] = []
  page.on('request', (r) => {
    if (r.method() === 'POST' && isUpload(new URL(r.url()))) posts.push(r)
  })
  return posts
}

/** 已經同意送雲端（存在瀏覽器設定，和即時頁共用）。 */
async function agreed(page: Page) {
  await page.addInitScript(() => localStorage.setItem('gc.settings.consentCloud', 'true'))
}

/** 讓符合的請求帶上 mock 的查詢參數（`?scenario=`、`?delay=`）。 */
async function withMockQuery(page: Page, match: (url: URL) => boolean, query: Record<string, string>) {
  await page.route(match, (route) => {
    const url = new URL(route.request().url())
    for (const [k, v] of Object.entries(query)) url.searchParams.set(k, v)
    return route.continue({ url: url.toString() })
  })
}

/**
 * mock 的工作每一步都跑（沒有跳過的）：把 System 1 對照改成「跳過」，驗跳過的步驟不列。
 * 排隊中（queued）每一站都要是 pending（合約），那時不改。
 */
async function skipSystem1(page: Page) {
  await page.route(isJob, async (route) => {
    const response = await route.fetch()
    const job = (await response.json()) as { state: string; stages: Record<string, unknown>[] }
    if (job.state !== 'queued')
      for (const s of job.stages)
        if (s.id === 'system1') Object.assign(s, { state: 'skipped', started_at: null, ms: null, progress: null, tool_calls: [], error: null })
    await route.fulfill({ response, json: job })
  })
}

/** 截圖前等小人的 3D 畫好（不然截到「Loading 3D…」）。 */
const figureReady = (page: Page) =>
  expect(page.locator('[data-figure] [data-testid="exercise-preview"][data-state="ready"]').first()).toBeVisible({ timeout: 15_000 })
const steps = (page: Page) => page.getByTestId('upload-steps').locator(':scope > li')
const status = (page: Page) => page.getByTestId('upload-status')

for (const { tag, viewport } of [
  { tag: '1440x900', viewport: { width: 1440, height: 900 } },
  { tag: '390x844', viewport: { width: 390, height: 844 } },
]) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('已同意：先選動作 → 選檔就開始（不按任何鈕）→ 每一步（跳過的不列）→ 自動到報告', async ({ page }, info) => {
      test.setTimeout(60_000)
      await agreed(page)
      await skipSystem1(page)
      const posts = trackUploads(page)

      // 先選動作：/upload 是選動作卡片
      await page.goto('/upload')
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('Upload a video')
      const picker = page.getByTestId('exercise-picker')
      await expect(picker.locator('[data-exercise]').first()).toBeVisible()
      await figureReady(page)
      await page.screenshot({ path: info.outputPath(`upload-pick-${tag}.png`) })
      await picker.locator('[data-exercise="bicep_curl"]').click()
      await expect(page).toHaveURL(/\/upload\/bicep_curl$/)
      await expect(page.getByTestId('exercise')).toHaveText('Dumbbell biceps curl')
      await expect(page.locator('[data-figure="bicep_curl"]')).toBeVisible()
      // 已同意：不顯示整段說明，只剩勾好的那一列
      await expect(page.getByTestId('consent-notice')).toHaveCount(0)
      await expect(page.getByRole('checkbox')).toBeChecked()
      await expect(status(page)).toHaveAttribute('data-phase', 'idle')
      await figureReady(page)
      await page.screenshot({ path: info.outputPath(`upload-ready-${tag}.png`) })

      await page.locator('input[type=file]').setInputFiles(assets.ok)
      await expect.poll(() => posts.length, '選了檔案就自動送出，不用按鈕').toBe(1)
      await expect(status(page)).toHaveAttribute('data-phase', 'analyzing')
      await expect(page).toHaveURL(/\/upload\/bicep_curl$/)

      // 同一頁看每一步：照 job 回應的站，跳過的（System 1 對照）不列
      const expected = done.stages.map((s) => s.id).filter((id) => id !== 'system1')
      await expect(steps(page)).toHaveCount(expected.length)
      expect(await steps(page).evaluateAll((lis) => lis.map((li) => li.getAttribute('data-stage')))).toEqual(expected)
      await expect(page.getByTestId('upload-steps').locator('[data-stage="pose"]')).toHaveAttribute('data-state', /running|done/, { timeout: 10_000 })
      await page.screenshot({ path: info.outputPath(`upload-progress-${tag}.png`) })

      // 跑完：每一步都有秒數、沒有跳過的列；接著自動到報告
      await expect(status(page)).toHaveAttribute('data-phase', 'done', { timeout: 20_000 })
      await expect(page.getByTestId('upload-steps').locator('[data-state=skipped]')).toHaveCount(0)
      const secs = await steps(page).getByTestId('stage-sec').allTextContents()
      expect(secs, `每一步的秒數：${secs.join('、')}`).toEqual(expected.map(() => expect.stringMatching(/^\d+\.\d s$/)))
      await page.screenshot({ path: info.outputPath(`upload-done-${tag}.png`) })
      await expect(page).toHaveURL(new RegExp(`/report/${done.session_id}$`), { timeout: 10_000 })
      expect(posts).toHaveLength(1)
      await page.unrouteAll({ behavior: 'ignoreErrors' })
      console.log(`[${tag}] POST /api/jobs：${posts.length} 次（沒按鈕）；列出的步驟：${expected.join('→')}；秒數：${secs.join('、')}`)
    })
  })
}

test('還沒同意：選了檔案也不送；勾了同意才開始，同意記在瀏覽器，重新整理後不再問', async ({ page }, info) => {
  const posts = trackUploads(page)
  await page.goto('/upload/bicep_curl')
  const notice = page.getByTestId('consent-notice')
  await expect(notice).toContainText('3 still frames are sent to a cloud AI model')
  await expect(notice).toContainText('kept for 24 hours')
  await expect(page.getByRole('checkbox')).not.toBeChecked()

  await page.locator('input[type=file]').setInputFiles(assets.ok)
  await expect(page.getByTestId('picked')).toContainText('pattern-5s.webm')
  await expect(page.getByTestId('problems')).toContainText('Tick the box above to agree. The analysis starts right after.')
  await page.waitForTimeout(800)
  expect(posts, '還沒同意：不能發出 POST /api/jobs').toHaveLength(0)
  await page.screenshot({ path: info.outputPath('upload-consent-390x844.png'), fullPage: true })

  await page.getByRole('checkbox').check()
  await expect.poll(() => posts.length, '勾了同意就開始').toBe(1)
  await expect(page.getByTestId('upload-status')).toHaveAttribute('data-phase', /uploading|analyzing/)
  await expect(page.getByTestId('problems')).toBeHidden()
  expect(await page.evaluate(() => localStorage.getItem('gc.settings.consentCloud'))).toBe('true')

  // 同意記住了：換一頁再回來，不再出現說明，選檔直接開始
  await page.goto('/upload/bicep_curl')
  await expect(notice).toHaveCount(0)
  await expect(page.getByRole('checkbox')).toBeChecked()
  await page.locator('input[type=file]').setInputFiles(assets.ok)
  await expect.poll(() => posts.length).toBe(2)

  // 取消勾選＝撤回：說明又出現，選檔不送
  await page.goto('/upload/bicep_curl')
  await page.getByRole('checkbox').uncheck()
  await expect(notice).toBeVisible()
  await page.locator('input[type=file]').setInputFiles(assets.ok)
  await page.waitForTimeout(800)
  expect(posts).toHaveLength(2)
  console.log(`[同意] 沒勾：0 次 → 勾了：1 次 → 記住後選檔：2 次 → 撤回後選檔：仍 ${posts.length} 次`)
})

test('分析失敗：顯示哪一步、原因，跳過的步驟不列；重選影片就重新開始', async ({ page }, info) => {
  test.setTimeout(60_000)
  await agreed(page)
  const posts = trackUploads(page)
  let failNext = true
  await page.route(isUpload, (route) => {
    const url = new URL(route.request().url())
    if (failNext) url.searchParams.set('scenario', 'failed')
    failNext = false
    return route.continue({ url: url.toString() })
  })
  await page.goto('/upload/bicep_curl')
  await page.locator('input[type=file]').setInputFiles(assets.ok)

  const panel = page.getByTestId('analysis-failed')
  await expect(panel).toBeVisible({ timeout: 20_000 })
  await expect(status(page)).toHaveAttribute('data-phase', 'failed')
  await expect(panel.getByTestId('failed-step')).toHaveText('Failed at: Pose')
  await expect(panel.getByTestId('failed-reason')).toContainText('Timed out')
  // failed.json：pose 之後每站都是 skipped → 只列到 pose
  const shown = failed.stages.filter((s) => s.state !== 'skipped').map((s) => s.id)
  await expect(steps(page)).toHaveCount(shown.length)
  await expect(page.getByTestId('upload-steps').locator('[data-state=skipped]')).toHaveCount(0)
  await expect(page.locator('.animate-spin')).toHaveCount(0)
  await page.screenshot({ path: info.outputPath('upload-failed-390x844.png'), fullPage: true })

  // 重選（同一支也可以）：重新上傳，失敗訊息收掉
  await page.locator('input[type=file]').setInputFiles(assets.ok)
  await expect.poll(() => posts.length).toBe(2)
  await expect(panel).toBeHidden()
  await expect(status(page)).toHaveAttribute('data-phase', /uploading|analyzing/)
  console.log(`[失敗] 列出：${shown.join('→')}；重選後 POST 共 ${posts.length} 次`)
})

test('上傳失敗（後端回 413）：顯示原因與上限，留在上傳頁；重選別支照樣能送', async ({ page }) => {
  await agreed(page)
  const posts = trackUploads(page)
  let reject = true
  await page.route(isUpload, (route) => {
    const url = new URL(route.request().url())
    if (reject) url.searchParams.set('scenario', 'too_large')
    reject = false
    return route.continue({ url: url.toString() })
  })
  await page.goto('/upload/bicep_curl')
  await page.locator('input[type=file]').setInputFiles(assets.ok)
  const failure = page.getByTestId('upload-failure')
  await expect(failure).toHaveAttribute('data-failure', 'too_large')
  await expect(failure).toContainText('File too large. The limit is 95 MB.')
  // 檔案本身的問題：不給「重試」同一支，要重選
  await expect(failure.getByRole('button', { name: 'Try again' })).toHaveCount(0)
  await expect(page).toHaveURL(/\/upload\/bicep_curl$/)

  await page.locator('input[type=file]').setInputFiles(assets.unreadable)
  await expect.poll(() => posts.length).toBe(2)
  await expect(failure).toBeHidden()
})

test('連不上（輪詢）：顯示「持續重試中」，不無限轉圈；恢復後接著跑完', async ({ page }) => {
  test.setTimeout(60_000)
  await agreed(page)
  let offline = true
  await page.route(isJob, (route) => {
    if (!offline) return route.continue()
    const url = new URL(route.request().url())
    url.searchParams.set('scenario', 'unreachable')
    return route.continue({ url: url.toString() })
  })
  await page.goto('/upload/bicep_curl')
  await page.locator('input[type=file]').setInputFiles(assets.ok)
  await expect(page.getByTestId('poll-error')).toContainText("Can't reach the server. Still trying…", { timeout: 10_000 })
  offline = false
  await expect(page.getByTestId('poll-error')).toBeHidden({ timeout: 10_000 })
  await expect(steps(page)).not.toHaveCount(0)
  await expect(page).toHaveURL(new RegExp(`/report/${done.session_id}$`), { timeout: 30_000 })
})

test('分析中離開再回來：不重送，同一頁接著看進度，好了照樣開報告', async ({ page }) => {
  test.setTimeout(60_000)
  await agreed(page)
  const posts = trackUploads(page)
  await page.goto('/upload/bicep_curl')
  await page.locator('input[type=file]').setInputFiles(assets.ok)
  await expect(status(page)).toHaveAttribute('data-phase', 'analyzing')
  await expect(steps(page)).not.toHaveCount(0)

  const nav = page.getByRole('navigation', { name: 'Main' })
  await nav.getByRole('link', { name: 'Settings', exact: true }).click()
  await expect(page).toHaveURL(/\/settings$/)
  await nav.getByRole('link', { name: 'Upload', exact: true }).click()
  await page.getByTestId('exercise-picker').locator('[data-exercise="bicep_curl"]').click()
  await expect(page).toHaveURL(/\/upload\/bicep_curl$/)
  await expect(page.getByTestId('picked')).toHaveCount(0)
  await expect(steps(page)).not.toHaveCount(0)
  await expect(page).toHaveURL(new RegExp(`/report/${done.session_id}$`), { timeout: 30_000 })
  expect(posts, '回來接著看，不重送').toHaveLength(1)
})

test('中文：動作名、步驟名照中文', async ({ page }) => {
  await agreed(page)
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  await withMockQuery(page, isUpload, { delay: '300' })
  await page.goto('/upload')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('上傳影片')
  await page.getByTestId('exercise-picker').locator('[data-exercise="bicep_curl"]').click()
  await expect(page.getByTestId('exercise')).toHaveText('啞鈴彎舉')
  await page.locator('input[type=file]').setInputFiles(assets.ok)
  await expect(page.getByTestId('upload-steps').locator('[data-stage="upload"]')).toContainText('上傳')
  await expect(page.getByTestId('upload-steps').locator('[data-stage="pose"]')).toContainText('骨架')
})

test('同意和即時頁共用（設定 consentCloud）：在即時頁按同意，上傳頁就不再問；在上傳頁撤回，即時頁又會問', async ({ page }) => {
  const nav = page.getByRole('navigation', { name: 'Main' })
  await page.goto('/live/bicep_curl')
  const live = page.getByTestId('live-consent')
  await expect(live).toHaveAttribute('data-state', 'ask')
  await live.getByRole('button', { name: 'Agree' }).click()
  await expect(live).toHaveCount(0)

  await nav.getByRole('link', { name: 'Upload', exact: true }).click()
  await page.getByTestId('exercise-picker').locator('[data-exercise="bicep_curl"]').click()
  await expect(page.getByTestId('consent-notice')).toHaveCount(0)
  await expect(page.getByRole('checkbox')).toBeChecked()
  await page.getByRole('checkbox').uncheck()
  await expect(page.getByTestId('consent-notice')).toBeVisible()

  await page.goto('/live/bicep_curl')
  await expect(live).toHaveAttribute('data-state', 'ask')
})
