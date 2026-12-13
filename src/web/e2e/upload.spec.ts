import { statSync } from 'node:fs'
import { basename } from 'node:path'
import { expect, test, type Page, type Request } from '@playwright/test'
import { BIG_BYTES, ensureAssets, type Assets } from './assets/make.ts'

// 上傳頁（mock）的守門與錯誤：三個守門（太大、太長、沒勾同意）都要顯示原因，而且真的沒有發出 POST /api/jobs。
// 後端回 413、429 等的處理、上限、讀不出長度、離開中止也在這裡。ROY-763 起選檔就自動上傳（已同意時），
// 進度在同一頁、不轉到分析中畫面；整條流程（選動作、每一步、自動開報告）在 upload-flow.spec.ts。

let assets: Assets
test.beforeAll(async ({ browser }) => {
  assets = await ensureAssets(browser)
})

const isUpload = (url: URL) => url.pathname === '/api/jobs'

/** 記下每個 POST /api/jobs（守門測試斷言「沒有發出上傳請求」用）。 */
function trackUploads(page: Page): Request[] {
  const posts: Request[] = []
  page.on('request', (r) => {
    if (r.method() === 'POST' && isUpload(new URL(r.url()))) posts.push(r)
  })
  return posts
}

/** 讓符合的 /api 請求帶上 C1c mock 的查詢參數（`?scenario=`、`?delay=`）。 */
async function withMockQuery(page: Page, match: (url: URL) => boolean, query: Record<string, string>) {
  await page.route(match, (route) => {
    const url = new URL(route.request().url())
    for (const [k, v] of Object.entries(query)) url.searchParams.set(k, v)
    return route.continue({ url: url.toString() })
  })
}

async function useChinese(page: Page) {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
}

/** 已經同意送雲端（設定 consentCloud）：選檔就自動上傳。 */
async function agreed(page: Page) {
  await page.addInitScript(() => localStorage.setItem('gc.settings.consentCloud', 'true'))
}

const UPLOAD_PAGE = '/upload/bicep_curl'
const pick = (page: Page, file: string) => page.locator('input[type=file]').setInputFiles(file)
const consent = (page: Page) => page.getByRole('checkbox')
const problems = (page: Page) => page.getByTestId('problems')
const phase = (page: Page) => page.getByTestId('upload-status')

/** 守門擋下後：再等一下，確定沒有晚到的上傳請求；把檔案、畫面上的原因、POST 次數印出來（證據）。 */
async function expectNoUpload(page: Page, posts: Request[], file: string) {
  await page.waitForTimeout(800)
  const reasons = await problems(page).locator('li').allTextContents()
  console.log(`[守門] ${basename(file)}（${statSync(file).size} bytes）→ 畫面：${reasons.join(' / ')}；POST /api/jobs 次數：${posts.length}`)
  expect(posts, '被擋下時不能發出 POST /api/jobs').toHaveLength(0)
}

test('合規的影片（已同意）：選檔就上傳 → 進度到 100% → 同一頁接著分析，送出的欄位對', async ({ page }, testInfo) => {
  await agreed(page)
  const posts = trackUploads(page)
  // 伺服器晚 1.5 秒才回，看得到上傳進度停在 100% 的樣子
  await withMockQuery(page, isUpload, { delay: '1500' })
  await page.goto(UPLOAD_PAGE)

  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Upload a video')
  await expect(page.getByTestId('limits')).toHaveText('Up to 95 MB and 60 seconds. Accepted: MP4, MOV, WebM.')
  // 檔案選擇器不加 capture（iOS 會變成 480×360 的相機錄影）
  await expect(page.locator('input[type=file]')).not.toHaveAttribute('capture')

  await pick(page, assets.ok)
  await expect(page.getByTestId('picked')).toContainText(/pattern-5s\.webm · \d+ KB · 5(\.0)? s/)
  const bar = page.getByRole('progressbar', { name: 'Upload progress' })
  await expect(bar).toHaveAttribute('aria-valuenow', '100')
  await expect(page.getByText('Uploading… 100%')).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('upload.png'), fullPage: true })

  await expect(phase(page)).toHaveAttribute('data-phase', 'analyzing')
  await expect(page).toHaveURL(/\/upload\/bicep_curl$/)
  expect(posts).toHaveLength(1)
  const body = posts[0]!.postDataBuffer()!.toString('latin1')
  expect(body).toContain('name="video"; filename="pattern-5s.webm"')
  for (const [name, value] of [
    ['exercise', 'bicep_curl'],
    ['lang', 'en'],
    ['consent_cloud', 'true'],
  ])
    expect(body).toContain(`name="${name}"\r\n\r\n${value}\r\n`)
  expect(body).toMatch(/name="user_id"\r\n\r\n[a-z0-9_-]{3,64}\r\n/)
})

test('還沒同意：說明 5 點都在；選檔只顯示要先勾同意', async ({ page }) => {
  await page.goto(UPLOAD_PAGE)
  const notice = page.getByTestId('consent-notice')
  await expect(notice).toContainText('3 still frames are sent to a cloud AI model')
  await expect(notice).toContainText('original file is deleted right after it is converted')
  await expect(notice).toContainText('kept for 24 hours')
  await expect(notice).toContainText('report is kept')
  await expect(notice).toContainText('Only film yourself')
})

test('守門 1：超過大小上限（96 MB 的真檔）→ 顯示原因，沒有發出上傳請求', async ({ page }) => {
  await agreed(page)
  const posts = trackUploads(page)
  await page.goto(UPLOAD_PAGE)
  await pick(page, assets.big)
  await expect(problems(page)).toContainText(`File too large: ${BIG_BYTES / 1_000_000} MB. The limit is 95 MB.`)
  await expectNoUpload(page, posts, assets.big)
})

test('守門 2：超過長度上限（65 秒）→ 顯示原因，沒有發出上傳請求', async ({ page }) => {
  await agreed(page)
  const posts = trackUploads(page)
  await page.goto(UPLOAD_PAGE)
  await pick(page, assets.long)
  await expect(problems(page)).toContainText(/Video too long: 65(\.\d)? s\. The limit is 60 s\./)
  await expectNoUpload(page, posts, assets.long)
})

test('守門 3：沒勾同意 → 顯示原因，沒有發出上傳請求；勾了就送出', async ({ page }) => {
  const posts = trackUploads(page)
  await page.goto(UPLOAD_PAGE)
  await pick(page, assets.ok)
  await expect(page.getByTestId('picked')).toContainText(' s')
  await expect(problems(page)).toContainText('Tick the box above to agree. The analysis starts right after.')
  await expectNoUpload(page, posts, assets.ok)

  // 對照：同一支影片勾了同意就會送出
  await consent(page).check()
  await expect(problems(page)).toBeHidden()
  await expect.poll(() => posts.length).toBe(1)
  await expect(phase(page)).toHaveAttribute('data-phase', /uploading|analyzing/)
  console.log(`[對照] 勾了同意 → POST /api/jobs 次數：${posts.length}`)
})

test('後端回 413：顯示「檔案太大」與上限值', async ({ page }) => {
  await useChinese(page)
  await agreed(page)
  await withMockQuery(page, isUpload, { scenario: 'too_large' })
  await page.goto(UPLOAD_PAGE)
  await pick(page, assets.ok)
  const failure = page.getByTestId('upload-failure')
  await expect(failure).toHaveAttribute('data-failure', 'too_large')
  await expect(failure).toContainText('檔案太大，上限是 95 MB。')
  await expect(page).toHaveURL(/\/upload\/bicep_curl$/)
})

test('後端回 429：顯示稍後再試', async ({ page }) => {
  await useChinese(page)
  await agreed(page)
  await withMockQuery(page, isUpload, { scenario: 'rate_limited' })
  await page.goto(UPLOAD_PAGE)
  await pick(page, assets.ok)
  const failure = page.getByTestId('upload-failure')
  await expect(failure).toHaveAttribute('data-failure', 'rate_limited')
  await expect(failure).toContainText('上傳太頻繁，請稍後再試。')
  // 太頻繁不是檔案的問題：可以「重試」同一支
  await expect(failure.getByRole('button', { name: '重試' })).toBeVisible()
})

test('後端回 unsupported_codec：建議改用頁面內錄影', async ({ page }) => {
  await agreed(page)
  await withMockQuery(page, isUpload, { scenario: 'unsupported_codec' })
  await page.goto(UPLOAD_PAGE)
  await pick(page, assets.ok)
  const failure = page.getByTestId('upload-failure')
  await expect(failure).toHaveAttribute('data-failure', 'unsupported_codec')
  // 改用即時頁錄這個動作（P0-5：舊的 /capture 不在導覽裡）
  await expect(failure.getByRole('link', { name: 'Record in the app' })).toHaveAttribute('href', '/live/bicep_curl')
})

test('上限讀 /api/limits，不寫死；讀不到用預設值並提示', async ({ page }) => {
  const limits = { max_bytes: 4_000_000, max_duration_sec: 3, accepted_types: ['video/webm'] }
  await page.route('**/api/limits', (route) => route.fulfill({ json: limits }))
  await page.goto(UPLOAD_PAGE)
  await expect(page.getByTestId('limits')).toHaveText('Up to 4 MB and 3 seconds. Accepted: WebM.')
  await pick(page, assets.ok)
  await expect(problems(page)).toContainText(/Video too long: 5(\.0)? s\. The limit is 3 s\./)
  await expect(page.getByTestId('limits-fallback')).toBeHidden()

  await page.unroute('**/api/limits')
  await withMockQuery(page, (u) => u.pathname === '/api/limits', { scenario: 'unreachable' })
  await page.reload()
  await expect(page.getByTestId('limits-fallback')).toBeVisible()
  await expect(page.getByTestId('limits')).toHaveText('Up to 95 MB and 60 seconds. Accepted: MP4, MOV, WebM.')
})

test('讀不出長度的檔：只檢查大小並提示，仍會送出', async ({ page }) => {
  await agreed(page)
  const posts = trackUploads(page)
  await page.goto(UPLOAD_PAGE)
  await pick(page, assets.unreadable)
  await expect(page.getByTestId('duration-unknown')).toBeVisible()
  await expect.poll(() => posts.length).toBe(1)
  await expect(phase(page)).toHaveAttribute('data-phase', /uploading|analyzing/)
})

test('頁面內錄的 WebM（MediaRecorder，檔頭沒有長度）：讀得出長度，長度守門照樣有效', async ({ page }) => {
  await agreed(page)
  const posts = trackUploads(page)
  // 上限調成 1 秒，用 2 秒的錄影就能驗長度守門
  await page.route('**/api/limits', (route) =>
    route.fulfill({ json: { max_bytes: 95_000_000, max_duration_sec: 1, accepted_types: ['video/webm'] } }),
  )
  await page.goto(UPLOAD_PAGE)
  await expect(page.getByTestId('limits')).toContainText('1 seconds')

  // 在頁面裡用 MediaRecorder 錄 2 秒畫布（D8a6 交棒的影片就是這種）；順便確認直接讀檔頭的長度是 Infinity
  const rec = await page.evaluate(async () => {
    const canvas = Object.assign(document.createElement('canvas'), { width: 160, height: 120 })
    const ctx = canvas.getContext('2d')!
    const recorder = new MediaRecorder(canvas.captureStream(15), { mimeType: 'video/webm' })
    const chunks: Blob[] = []
    recorder.ondataavailable = (e) => chunks.push(e.data)
    const stopped = new Promise((r) => (recorder.onstop = r))
    recorder.start(200)
    const t0 = performance.now()
    while (performance.now() - t0 < 2000) {
      ctx.fillStyle = `hsl(${Math.round((performance.now() - t0) / 6) % 360} 80% 50%)`
      ctx.fillRect(0, 0, 160, 120)
      await new Promise((r) => setTimeout(r, 50))
    }
    recorder.stop()
    await stopped
    const blob = new Blob(chunks, { type: 'video/webm' })
    const video = document.createElement('video')
    video.preload = 'metadata'
    const url = URL.createObjectURL(blob)
    video.src = url
    await new Promise((r) => (video.onloadedmetadata = r))
    const headerDuration = String(video.duration)
    URL.revokeObjectURL(url)
    const bytes = new Uint8Array(await blob.arrayBuffer())
    let bin = ''
    for (const b of bytes) bin += String.fromCharCode(b)
    return { b64: btoa(bin), headerDuration }
  })
  expect(rec.headerDuration, '錄出來的 WebM 檔頭沒有長度（這條測試才有意義）').toBe('Infinity')

  await page.locator('input[type=file]').setInputFiles({
    name: 'recorded.webm',
    mimeType: 'video/webm',
    buffer: Buffer.from(rec.b64, 'base64'),
  })
  await expect(page.getByTestId('picked')).toContainText(/recorded\.webm · \d+ KB · [12]\.\d s/)
  await expect(page.getByTestId('duration-unknown')).toBeHidden()
  await expect(problems(page)).toContainText(/Video too long: [12]\.\d s\. The limit is 1 s\./)
  await page.waitForTimeout(800)
  console.log(`[錄影] 檔頭長度 ${rec.headerDuration} → 畫面：${await page.getByTestId('picked').innerText()}；POST /api/jobs 次數：${posts.length}`)
  expect(posts).toHaveLength(0)
})

test('上傳中離開這頁：中止上傳，不會在別頁被轉走', async ({ page }) => {
  await agreed(page)
  const aborted: string[] = []
  page.on('requestfailed', (r) => {
    if (r.method() === 'POST' && isUpload(new URL(r.url()))) aborted.push(r.failure()?.errorText ?? '')
  })
  // 伺服器晚 3 秒才回：上傳還沒結束就點導覽列去別頁
  await withMockQuery(page, isUpload, { delay: '3000' })
  await page.goto(UPLOAD_PAGE)
  await pick(page, assets.ok)
  await expect(page.getByTestId('upload-progress')).toBeVisible()
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Settings', exact: true }).click()
  await expect(page).toHaveURL(/\/settings$/)
  await page.waitForTimeout(4000)
  console.log(`[離開] 4 秒後網址：${new URL(page.url()).pathname}；被中止的 POST：${aborted.join('、') || '無'}`)
  await expect(page).toHaveURL(/\/settings$/)
  expect(aborted).toHaveLength(1)
})

test('舊網址 /upload?exercise=x 轉到 /upload/x；動作照路徑上的（ROY-769），畫面顯示目錄的名稱不顯示代號', async ({ page }) => {
  await page.goto('/upload?exercise=bicep_curl')
  await expect(page).toHaveURL(/\/upload\/bicep_curl$/)
  await expect(page.getByTestId('exercise')).toHaveAttribute('data-exercise', 'bicep_curl')
  await expect(page.getByTestId('exercise')).toHaveText('Dumbbell biceps curl')

  // 不是預設動作（彎舉）的也照路徑：證明讀的是路徑參數，不是退回預設
  await page.goto('/upload?exercise=lateral_raise')
  await expect(page).toHaveURL(/\/upload\/lateral_raise$/)
  await expect(page.getByTestId('exercise')).toHaveAttribute('data-exercise', 'lateral_raise')
  await expect(page.getByTestId('exercise')).toHaveText('Lateral raise')
  await page.goto('/upload/goblet_squat')
  await expect(page).toHaveURL(/\/upload\/goblet_squat$/)
  await expect(page.getByTestId('exercise')).toHaveAttribute('data-exercise', 'goblet_squat')

  // 「換動作」回選動作卡片
  await page.getByRole('link', { name: 'Change exercise' }).click()
  await expect(page).toHaveURL(/\/upload$/)
  await expect(page.getByTestId('exercise-picker')).toBeVisible()
})
