import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

/**
 * D8b1 步驟 2：重播。讀 public/replay/ 裡 index.json 的 default 那一場（scripts/record-replay.mjs 打真後端錄的），
 * 切到重播 → 分析中 → 分析畫面；每頁都有 REPLAY 標籤、日期、commit；進度照原本的間隔出現。
 * 不需要後端（mock project 跑，CI 也跑）。
 */
const REPLAY = fileURLToPath(new URL('../public/replay/', import.meta.url))
const index = JSON.parse(readFileSync(join(REPLAY, 'index.json'), 'utf8')) as { default: string }
const RUN = index.default
const manifest = JSON.parse(readFileSync(join(REPLAY, RUN, 'manifest.json'), 'utf8'))
type Entry = { method: string; path: string; status: number; t_ms: number; file: string }
const entries: Entry[] = manifest.responses
const body = (e: Entry) => JSON.parse(readFileSync(join(REPLAY, RUN, e.file), 'utf8'))
const jobPath = `/api/jobs/${encodeURIComponent(manifest.job_id)}`
const uploadAt = entries.find((e) => e.method === 'POST' && e.path === '/api/jobs')!.t_ms

/** 紀錄裡每一筆進度：從上傳起算幾毫秒、完成了幾站。 */
const recorded = entries
  .filter((e) => e.method === 'GET' && e.path === jobPath)
  .map((e) => {
    const job = body(e)
    return { ms: e.t_ms - uploadAt, done: job.stages.filter((s: { state: string }) => s.state === 'done').length, state: job.state }
  })

async function expectBanner(page: Page) {
  const banner = page.getByTestId('replay-banner')
  await expect(banner).toBeVisible()
  await expect(banner).toHaveAttribute('data-commit', manifest.backend_commit)
  await expect(banner).toHaveAttribute('data-recorded-at', manifest.recorded_at)
  await expect(banner).toContainText('REPLAY')
  await expect(banner).toContainText(manifest.backend_commit)
  await expect(banner).toContainText(manifest.recorded_at.slice(0, 10))
}

test('切到重播 → 分析中 → 分析畫面：每頁有 REPLAY、日期、commit，進度照原本的間隔', async ({ page }) => {
  test.setTimeout(60_000)
  await page.goto('/replay')
  await expect(page.getByTestId('replay-info')).toBeVisible()
  await expect(page.getByTestId('replay-commit')).toHaveText(manifest.backend_commit)

  await page.getByTestId('replay-start').click()
  const t0 = Date.now()
  await expect(page).toHaveURL(new RegExp(`/job/${manifest.job_id}$`))
  await expect(page.getByTestId('mode-badge')).toHaveAttribute('data-mode', 'replay')
  await expectBanner(page)

  // 每 100 ms 看一次畫面上完成了幾站，記下每個數字第一次出現的時間
  const seen: { ms: number; done: number }[] = []
  while (Date.now() - t0 < 30_000 && !/\/report\//.test(page.url())) {
    const done = await page.locator('li[data-stage][data-state=done]').count().catch(() => -1)
    if (done >= 0 && seen.at(-1)?.done !== done) seen.push({ ms: Date.now() - t0, done })
    await page.waitForTimeout(100)
  }
  // 全部完成時分析中畫面會直接轉到分析畫面（看不到最後一格）：轉頁的時間就是全部完成的時間
  const finalDone = recorded.at(-1)!.done
  if (/\/report\//.test(page.url()) && seen.at(-1)?.done !== finalDone) seen.push({ ms: Date.now() - t0, done: finalDone })
  console.log(`[紀錄] ${RUN}：${recorded.map((r) => `${r.ms} ms 完成 ${r.done} 站（${r.state}）`).join('；')}`)
  console.log(`[重播] ${seen.map((s) => `${s.ms} ms 完成 ${s.done} 站`).join('；')}`)

  // 紀錄裡完成站數每次變多，重播畫面也在差不多的時間變多（畫面每秒輪詢一次，最多晚 1.5 秒；不能早到）
  const changes = recorded.filter((r, i) => i === 0 || r.done !== recorded[i - 1].done)
  expect(changes.length, '紀錄裡至少要有兩個不同的進度').toBeGreaterThanOrEqual(2)
  for (const c of changes) {
    const shown = seen.find((s) => s.done >= c.done)
    expect(shown, `畫面沒出現完成 ${c.done} 站`).toBeTruthy()
    expect(shown!.ms, `完成 ${c.done} 站：重播 ${shown!.ms} ms，紀錄 ${c.ms} ms`).toBeGreaterThanOrEqual(c.ms - 300)
    expect(shown!.ms, `完成 ${c.done} 站：重播 ${shown!.ms} ms，紀錄 ${c.ms} ms`).toBeLessThanOrEqual(c.ms + 1500)
  }

  // 全部完成 → 轉到分析畫面，標籤還在
  await expect(page).toHaveURL(new RegExp(`/report/${manifest.session_id}$`))
  await expectBanner(page)
  const session = entries.find((e) => e.method === 'GET' && e.path === `/api/sessions/${manifest.session_id}`)
  if (session?.status === 200) {
    await expect(page.getByTestId('analysis')).toBeVisible()
    console.log(`[分析畫面] 紀錄有 session（200）：分析畫面顯示`)
  } else {
    // 這場紀錄的後端還沒寫 session：畫面照實顯示錄到的錯誤，不自己補資料
    await expect(page.getByRole('alert')).toContainText(body(session!).error.message)
    console.log(`[分析畫面] 紀錄的 session 是 ${session?.status}：畫面顯示錄到的錯誤「${body(session!).error.message}」`)
  }
  await page.screenshot({ path: test.info().outputPath('replay-report.png'), fullPage: true })
})

test('先紅後綠：manifest 的 source 不是 live-backend 就拒絕載入並寫原因；真的紀錄載得進去', async ({ page }) => {
  const fake = { ...manifest, source: 'mock-fixture' }
  await page.route(`**/replay/${RUN}/manifest.json`, (route) => route.fulfill({ json: fake }))
  await page.goto('/replay')
  const rejected = page.getByTestId('replay-rejected')
  await expect(rejected).toBeVisible()
  await expect(page.getByTestId('replay-reason')).toContainText('"mock-fixture"')
  await expect(page.getByTestId('replay-reason')).toContainText('live-backend')
  await expect(page.getByTestId('replay-start')).toBeDisabled()
  console.log(`[紅] source=mock-fixture → ${await page.getByTestId('replay-reason').textContent()}`)

  // 冒充的紀錄就算硬切到重播模式，API 也拿不到資料
  await page.evaluate(() => localStorage.setItem('gc.settings.mode', '"replay"'))
  await page.goto(`/job/${manifest.job_id}`)
  await expect(page.getByTestId('replay-banner')).toContainText('mock-fixture')
  await expect(page.locator('li[data-stage]')).toHaveCount(0)

  await page.unroute(`**/replay/${RUN}/manifest.json`)
  await page.goto('/replay')
  await expect(page.getByTestId('replay-info')).toBeVisible()
  await expect(page.getByTestId('replay-rejected')).toHaveCount(0)
  await expect(page.getByTestId('replay-start')).toBeEnabled()
  console.log(`[綠] 真的紀錄 ${RUN}（source=${manifest.source}）載入成功`)
})

test('後端連不上：10 秒內出現提示，按「改用重播」進得了重播', async ({ page }) => {
  await page.goto('/')
  // 指到一個沒人聽的埠：等同後端關掉
  await page.evaluate(() => {
    localStorage.setItem('gc.settings.mode', '"live"')
    localStorage.setItem('gc.settings.apiBase', '"http://127.0.0.1:9"')
  })
  const t0 = Date.now()
  await page.reload()
  await expect(page.getByTestId('backend-down')).toBeVisible({ timeout: 10_000 })
  console.log(`[連不上] 開頁後 ${Date.now() - t0} ms 出現提示：${await page.getByTestId('backend-down').innerText()}`)
  await page.screenshot({ path: test.info().outputPath('backend-down.png') })

  await page.getByTestId('switch-to-replay').click()
  await expect(page).toHaveURL(/\/replay$/)
  await expect(page.getByTestId('mode-badge')).toHaveAttribute('data-mode', 'replay')
  await expect(page.getByTestId('backend-down')).toHaveCount(0)
  await expectBanner(page)
  await page.getByTestId('replay-start').click()
  await expect(page).toHaveURL(new RegExp(`/job/${manifest.job_id}$`))
  await expect(page.locator('li[data-stage]').first()).toBeVisible()
  console.log('[改用重播] 進到重播的分析中畫面')
})
