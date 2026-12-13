import { expect, test, type Page } from '@playwright/test'
import { ensureAssets } from './assets/make.ts'

/**
 * D8b1 步驟 1：前端打真後端（live project；有設 GC_E2E_BACKEND_URL 或 E2E_LIVE_API_BASE 才跑）。
 *   GC_E2E_BACKEND_URL=http://localhost:<port> GC_E2E_ACCESS_CODE=<示範碼> npm --prefix src/web run e2e -- e2e/slice.live.spec.ts
 * 後端的 CORS 要允許這個 dev server 的來源（預設 http://localhost:5173；E2E_PORT 換埠時跟著換）。
 * 影片預設用程式產生的彩條（不需要真人）；要真的分析出曲線與骨架，用 GC_E2E_VIDEO 指一支真的動作影片。
 */
const BASE = (process.env.GC_E2E_BACKEND_URL || process.env.E2E_LIVE_API_BASE || '').replace(/\/+$/, '')
const CODE = process.env.GC_E2E_ACCESS_CODE || process.env.E2E_LIVE_ACCESS_CODE || ''
const EXERCISE = process.env.GC_E2E_EXERCISE ?? 'bicep_curl'
const ANALYSIS_TIMEOUT_MS = Number(process.env.GC_E2E_TIMEOUT_S ?? 300) * 1000

async function useLive(page: Page, settings: { apiBase?: string; accessCode?: string } = {}) {
  await page.goto('/')
  await page.evaluate(
    ({ apiBase, accessCode }) => {
      localStorage.setItem('gc.settings.mode', JSON.stringify('live'))
      localStorage.setItem('gc.settings.apiBase', JSON.stringify(apiBase))
      localStorage.setItem('gc.settings.accessCode', JSON.stringify(accessCode))
    },
    { apiBase: settings.apiBase ?? BASE, accessCode: settings.accessCode ?? CODE },
  )
  await page.reload()
  await expect(page.getByTestId('mode-badge')).toHaveAttribute('data-mode', 'live')
}

async function video(page: Page): Promise<string> {
  return process.env.GC_E2E_VIDEO ?? (await ensureAssets(page.context().browser()!)).ok
}

async function pickAndSubmit(page: Page, file: string) {
  // 查詢字串帶動作：ROY-769 改成 /upload/<動作> 後，舊網址會自己轉過去，兩種都通
  await page.goto(`/upload?exercise=${EXERCISE}`)
  await page.locator('input[type=file]').setInputFiles(file)
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: /^(Upload and analyze|上傳並分析)$/ }).click()
}

/** 設定頁「真後端」區塊：填示範碼、按測試連線，回傳守門的結果（ok／bad／empty）。 */
async function setCodeInSettings(page: Page, code: string) {
  await page.goto('/settings')
  await page.getByTestId('backend-code').fill(code)
  await page.getByTestId('backend-test').click()
  const result = page.getByTestId('backend-result')
  await expect(result).toHaveAttribute('data-kind', 'ok', { timeout: 15_000 })
  return { guard: await result.getAttribute('data-guard'), text: await result.innerText() }
}

test.beforeAll(() => {
  if (!BASE) throw new Error('沒設 GC_E2E_BACKEND_URL（或 E2E_LIVE_API_BASE）')
})

test('真上傳 → 真輪詢 → 真報告 → 分析畫面的曲線與骨架有資料', async ({ page }) => {
  test.setTimeout(ANALYSIS_TIMEOUT_MS + 60_000)
  await useLive(page)
  const file = await video(page)
  const health = await (await fetch(`${BASE}/api/health`)).json()
  console.log(`[後端] commit=${health.commit} runner=${health.runner} namespaces=${JSON.stringify(health.namespaces)}`)

  const t0 = Date.now()
  await pickAndSubmit(page, file)
  await expect(page).toHaveURL(/\/job\/[^/]+$/, { timeout: 120_000 })
  const tUploaded = Date.now()
  const jobId = page.url().split('/job/')[1]
  await expect(page).toHaveURL(/\/report\/[^/]+$/, { timeout: ANALYSIS_TIMEOUT_MS })
  const tDone = Date.now()
  const sessionId = page.url().split('/report/')[1]
  console.log(`[分段] 上傳 ${tUploaded - t0} ms → 分析 ${tDone - tUploaded} ms（job ${jobId}，session ${sessionId}）`)

  // 分析畫面或錯誤訊息，先出現的那個；是錯誤就把畫面上的原因印出來（例：後端沒寫 session）
  const analysis = page.getByTestId('analysis')
  const alert = page.locator('main [role=alert]')
  await expect(analysis.or(alert).first()).toBeVisible({ timeout: 30_000 })
  if (await alert.isVisible()) throw new Error(`分析畫面沒出來：${(await alert.innerText()).replace(/\s+/g, ' ')}`)
  const tShown = Date.now()
  console.log(`[分段] 分析畫面出現 ${tShown - tDone} ms；全程 ${tShown - t0} ms`)

  // 角度曲線：有線、而且不是空路徑
  const line = page.getByTestId('chart-line')
  await expect(line).toHaveAttribute('d', /^M.*L.*L/, { timeout: 15_000 })
  // 骨架：疊圖的 canvas 畫了關節
  const overlay = page.getByTestId('overlay')
  await expect
    .poll(async () => Object.keys(JSON.parse((await overlay.getAttribute('data-drawn')) ?? '{}').skeleton ?? {}).length, {
      timeout: 15_000,
    })
    .toBeGreaterThan(0)
  console.log(`[分析畫面] 曲線點數 ${((await line.getAttribute('d')) ?? '').split('L').length}；骨架有畫`)
  await page.screenshot({ path: test.info().outputPath('live-report.png'), fullPage: true })
})

test('先紅後綠（守門）：設定頁填錯示範碼，上傳回 401 並顯示示範碼不對；填對後上傳成功', async ({ page }) => {
  test.setTimeout(120_000)
  if (!CODE) test.skip(true, '後端沒開守門（沒設 GC_E2E_ACCESS_CODE）：這條要對有示範碼的後端跑')
  await useLive(page)
  const file = await video(page)

  const bad = await setCodeInSettings(page, `${CODE}-wrong`)
  expect(bad.guard).toBe('bad')
  console.log(`[紅] 設定頁測試連線：${bad.text.replace(/\s+/g, ' ')}`)
  const posts: number[] = []
  page.on('response', (r) => {
    if (r.request().method() === 'POST' && r.url().endsWith('/api/jobs')) posts.push(r.status())
  })
  await pickAndSubmit(page, file)
  const failure = page.getByTestId('upload-failure')
  await expect(failure).toHaveAttribute('data-failure', 'unauthorized')
  await expect(failure).toContainText(/Access code missing or wrong|通行碼沒填或不對/)
  expect(posts).toEqual([401])
  console.log(`[紅] POST /api/jobs → ${posts.join(',')}；畫面：${(await failure.innerText()).replace(/\s+/g, ' ')}`)

  const good = await setCodeInSettings(page, CODE)
  expect(good.guard).toBe('ok')
  console.log(`[綠] 設定頁測試連線：${good.text.replace(/\s+/g, ' ')}`)
  await pickAndSubmit(page, file)
  await expect(page).toHaveURL(/\/job\/[^/]+$/, { timeout: 60_000 })
  expect(posts).toEqual([401, 202])
  console.log(`[綠] POST /api/jobs → ${posts.join(',')}；轉到 ${new URL(page.url()).pathname}`)
})

test('後端關掉：10 秒內出現連不上的提示', async ({ page }) => {
  // 同一台主機上沒人聽的埠（等同後端關掉）；要測真的關掉，見 README「接真後端」
  const dead = new URL(BASE)
  dead.port = '9'
  await useLive(page, { apiBase: dead.origin })
  const t0 = Date.now()
  await page.reload()
  await expect(page.getByTestId('backend-down')).toBeVisible({ timeout: 10_000 })
  console.log(`[連不上] ${Date.now() - t0} ms 出現提示`)
  await useLive(page)
  await expect(page.getByTestId('backend-down')).toHaveCount(0, { timeout: 10_000 })
  console.log('[恢復] 改回真的後端網址，提示消失')
})
