/// <reference lib="dom" />
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test'
import { testVideo } from './analysis.fixtures.ts'

/**
 * 主線全程（mock）：首頁 → 選彎舉 → 動作說明 → 擺手機 → 選片上傳 → 分析中 → 分析畫面，一支測試走完，
 * 手機（390×844）與桌機（1280×800）各一次。之後每張前端 PR 都要過這支。
 *
 * - API 全部打 C1c 的 mock（dev server 的 Worker），不攔 JSON：上傳拿到 job_id、輪詢到 done、轉到 session。
 *   只有影片的位元組由測試供應（mock 的 pattern.mp4 要系統 ffmpeg 產生、Chromium 也解不了 H.264），
 *   給的就是剛剛上傳的那支合成影片。
 * - 英文模式（預設）每一頁都掃畫面文字與 aria-label／title／alt／placeholder，不能有中日韓字元。
 * - 3D 預覽、角度曲線：元件存在才斷言畫布／曲線，不存在只斷言占位或略過。
 * - `GC_SCREENSHOTS=1`：每頁存一張 PNG 到 test-results/（CI 存成產物，不進 repo）。
 * - 這條路要的畫面（首頁、動作說明、上傳、分析中）少了哪一個，測試直接失敗並寫缺哪個（不 skip：畫面被刪或搬走正是要抓的迴歸）。
 */

const FIXTURES = join(import.meta.dirname, '../../../contracts/fixtures')
const read = (path: string) => JSON.parse(readFileSync(join(FIXTURES, path), 'utf8'))
/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON */
const catalog = read('catalog/exercises.json')
const series = read('series/bicep_curl_6reps.json')
const job = read('job/done.json')
const curl = catalog.exercises.find((e: any) => e.id === 'bicep_curl')
const SESSION_ID: string = job.session_id

const SHOTS = process.env.GC_SCREENSHOTS === '1'

/** 這條路經過的畫面：每個畫面一個 `features/<名>/route.tsx`（分析畫面已在 repo）。 */
const PAGES = ['home', 'exercise', 'upload', 'job']
const missing = PAGES.filter((name) => !existsSync(join(import.meta.dirname, '../src/features', name, 'route.tsx')))

/** 中日韓字元：CJK 標點、平假名／片假名、CJK 統一表意文字（含擴充 A）、相容表意文字、韓文、全形符號。 */
const CJK = /[　-〿぀-ヿ㐀-䶿一-鿿豈-﫿가-힯＀-￯]/

/** 頁面上看得到的字和無障礙文字裡含中日韓字元的片段（每段截 40 字）。 */
async function cjkOnPage(page: Page): Promise<string[]> {
  const texts = await page.evaluate(() => {
    const out = [document.title, document.body.innerText]
    for (const el of document.querySelectorAll('[aria-label],[title],[alt],[placeholder]'))
      for (const a of ['aria-label', 'title', 'alt', 'placeholder']) {
        const v = el.getAttribute(a)
        if (v) out.push(`${a}=${v}`)
      }
    return out
  })
  return texts
    .flatMap((t) => t.split('\n'))
    .filter((line) => CJK.test(line))
    .map((line) => line.trim().slice(0, 40))
}

/** 每一頁：斷言完關鍵元素後掃中日韓字元、需要時截圖（給 part 就只截那一段，否則捲回頂端截整頁）。 */
async function checkpoint(page: Page, info: TestInfo, step: string, tag: string, part?: Locator) {
  const hits = await cjkOnPage(page)
  expect(hits, `英文模式「${step}」頁有中日韓字元`).toEqual([])
  if (!SHOTS) return
  const path = info.outputPath(`slice-${step}-${tag}.png`)
  if (part) return void (await part.screenshot({ path }))
  // 捲過的頁面直接截整頁，固定在上方的標題列會印在頁面中間
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path, fullPage: true })
}

/** 影片：session 的 video_url 指到的端點回剛剛上傳的那支（支援 Range，影片才能跳）。 */
async function serveVideo(page: Page, file: string) {
  const buf = readFileSync(file)
  const path = `/api/sessions/${SESSION_ID}/video`
  await page.route((url) => url.pathname === path, (route) => {
    const m = /bytes=(\d+)-(\d*)/.exec(route.request().headers().range ?? '')
    const head = { 'content-type': 'video/webm', 'accept-ranges': 'bytes' }
    if (!m) return route.fulfill({ status: 200, body: buf, headers: head })
    const start = Number(m[1])
    const end = m[2] ? Math.min(Number(m[2]), buf.length - 1) : buf.length - 1
    return route.fulfill({
      status: 206,
      body: buf.subarray(start, end + 1),
      headers: { ...head, 'content-range': `bytes ${start}-${end}/${buf.length}` },
    })
  })
}

const VIEWPORTS = [
  { tag: '390x844', viewport: { width: 390, height: 844 } },
  { tag: '1280x800', viewport: { width: 1280, height: 800 } },
]

for (const { tag, viewport } of VIEWPORTS) {
  test.describe(tag, () => {
    test.use({ viewport })

    test('首頁 → 選彎舉 → 動作說明 → 擺手機 → 選片上傳 → 分析中 → 分析畫面', async ({ page }, info) => {
      // mock 的工作約 10.5 秒跑完；整條路加上產生影片，給 2 分鐘
      test.setTimeout(120_000)
      expect(missing, `這條路的畫面不見了：缺 features/{${missing.join(',')}}/route.tsx`).toEqual([])
      const clip = await testVideo(page, series.duration_sec)
      await serveVideo(page, clip)

      // 1. 首頁：動作清單來自 /api/exercises，彎舉可以點
      await page.goto('/')
      // 第一次進站會跳「填背景」表單：這條路按 Later 跳過（填表本身由首頁的測試驗）
      const firstVisit = page.getByRole('dialog', { name: 'Tell us a little about you' })
      await expect(firstVisit).toBeVisible()
      await checkpoint(page, info, '1-home-first-visit', tag)
      await firstVisit.getByRole('button', { name: 'Later' }).click()
      await expect(firstVisit).toHaveCount(0)
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
      const available = page.getByTestId('exercises-available')
      const curlLink = available.locator('a[data-exercise="bicep_curl"]')
      await expect(curlLink).toContainText(curl.name.en)
      await checkpoint(page, info, '1-home', tag)

      // 2. 選彎舉 → 動作說明：名稱、要領（跟目錄一樣多條）、常見錯誤、3D 預覽位
      await curlLink.click()
      await expect(page).toHaveURL(/\/exercise\/bicep_curl$/)
      await expect(page.getByRole('heading', { level: 1 })).toHaveText(curl.name.en)
      await expect(page.getByTestId('cues').locator('li')).toHaveCount(curl.cues.length)
      await expect(page.getByTestId('cues')).toContainText(curl.cues[0].en)
      await expect(page.getByTestId('common-errors').locator('li')).toHaveCount(curl.common_errors.length)
      const preview = page.getByTestId('preview-slot')
      await expect(preview).toBeVisible()
      // D9a3 的 3D 元件合併前是占位框；有元件時才斷言畫布
      await expect(preview.locator('canvas, [data-testid=preview-placeholder]').first()).toBeVisible()
      if ((await preview.getByTestId('preview-placeholder').count()) === 0) await expect(preview.locator('canvas')).toBeVisible()
      await checkpoint(page, info, '2-exercise', tag)

      // 3. 擺手機（動作說明頁的「Set up your phone」段）：拍攝角度、要入鏡的部位、提示
      const camera = page.getByRole('heading', { name: 'Set up your phone' })
      await camera.scrollIntoViewIfNeeded()
      await expect(camera).toBeVisible()
      await expect(page.getByTestId('camera-views')).toBeVisible()
      await expect(page.getByTestId('camera-parts')).toBeVisible()
      await expect(page.getByTestId('camera-tips')).toHaveText(curl.camera.tips.en)
      await checkpoint(page, info, '3-setup-camera', tag, page.getByRole('region', { name: 'Set up your phone' }))

      // 4. 選片上傳：動作帶過來、選檔、勾同意、進度到 100%
      await page.getByRole('link', { name: 'Upload a video' }).click()
      await expect(page).toHaveURL(/\/upload\?exercise=bicep_curl$/)
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('Upload a set')
      await expect(page.getByTestId('exercise')).toContainText('bicep_curl')
      await expect(page.getByTestId('consent-notice').locator('li')).not.toHaveCount(0)
      await page.locator('input[type=file]').setInputFiles(clip)
      await expect(page.getByTestId('picked')).toContainText(/ · \d+(\.\d)? s/)
      await page.getByRole('checkbox').check()
      await checkpoint(page, info, '4-upload', tag)
      await page.getByRole('button', { name: 'Upload and analyze' }).click()

      // 5. 分析中：網址帶 job_id、步驟清單照 job 的站數、看得到進行中
      await expect(page).toHaveURL(/\/job\/mock-[0-9a-z]+$/)
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('Analyzing your set')
      const log = page.getByTestId('progress-log')
      await expect(log.locator(':scope > li')).toHaveCount(job.stages.length)
      // mock 的工作約 10.5 秒跑完就自動轉頁：狀態也接受 done，掃字和截圖緊接著做
      await expect(page.getByTestId('job-state')).toHaveAttribute('data-state', /^(queued|running|done)$/)
      await checkpoint(page, info, '5-job', tag)

      // 6. 跑完自動轉到分析畫面
      await expect(page).toHaveURL(new RegExp(`/report/${SESSION_ID}$`), { timeout: 30_000 })
      await expect(page.getByTestId('analysis')).toBeVisible()
      const video = page.getByTestId('video')
      await expect(video).toBeVisible()
      await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThanOrEqual(1)
      const panels = page.getByTestId('panels')
      for (const id of ['header', 'phase', 'rep_chips', 'rep_numbers', 'frame_values', 'checklist', 'advice', 'not_visible'])
        await expect(panels.locator(`[data-panel="${id}"]`), `分析畫面少了 ${id} 面板`).toBeVisible()
      // 角度曲線（D8a8 步驟 3）存在才斷言
      if ((await panels.locator('[data-panel="angle_chart"]').count()) > 0) await expect(page.getByTestId('chart-line')).toBeVisible()
      await expect(page.getByTestId('checklist').locator('[data-check-id]').first()).toBeVisible()
      await expect(page.getByTestId('advice')).toBeVisible()
      await checkpoint(page, info, '6-analysis', tag)
    })
  })
}
