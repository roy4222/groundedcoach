/// <reference lib="dom" />
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, type Locator, type Page, type TestInfo } from '@playwright/test'

/**
 * 主線（mock）共用：首頁 → 選彎舉 → 動作說明 → 擺手機 → 選片上傳 → 分析中 → 分析畫面。
 * ROY-755 把原本一支走完的 slice.mock.spec.ts 依頁拆成 slice-<頁>.spec.ts，之後每張頁面票只改自己那頁。
 * 每支從自己那頁開始，最後點到下一頁（或等它自動轉頁）並斷言網址：頁和頁之間的連結還是一段一段都驗到。
 *
 * - API 全部打 C1c 的 mock（dev server 的 Worker），不攔 JSON：上傳拿到 job_id、輪詢到 done、轉到 session。
 *   只有影片的位元組由測試供應（mock 的 pattern.mp4 要系統 ffmpeg 產生、Chromium 也解不了 H.264），
 *   給的就是上傳的那支合成影片。
 * - 英文模式（預設）每一頁都掃畫面文字與 aria-label／title／alt／placeholder，不能有中日韓字元。
 * - 3D 預覽、角度曲線：元件存在才斷言畫布／曲線，不存在只斷言占位或略過。
 * - `GC_SCREENSHOTS=1`：每頁存一張 PNG 到 test-results/（CI 存成產物，不進 repo）。
 * - 這條路要的畫面少了哪一個，測試直接失敗並寫缺哪個（不 skip：畫面被刪或搬走正是要抓的迴歸）。
 */

const FIXTURES = join(import.meta.dirname, '../../../contracts/fixtures')
const read = (path: string) => JSON.parse(readFileSync(join(FIXTURES, path), 'utf8'))
/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON */
const catalog = read('catalog/exercises.json')
export const series = read('series/bicep_curl_6reps.json')
export const job = read('job/done.json')
export const curl = catalog.exercises.find((e: any) => e.id === 'bicep_curl')
export const SESSION_ID: string = job.session_id

const SHOTS = process.env.GC_SCREENSHOTS === '1'

export const VIEWPORTS = [
  { tag: '390x844', viewport: { width: 390, height: 844 } },
  { tag: '1280x800', viewport: { width: 1280, height: 800 } },
]

/** 這條路經過的畫面：每個畫面一個 `features/<名>/route.tsx`。回傳缺的那些。 */
export function missingPages(names: string[]): string[] {
  return names.filter((name) => !existsSync(join(import.meta.dirname, '../src/features', name, 'route.tsx')))
}

/** 中日韓字元：CJK 標點、平假名／片假名、CJK 統一表意文字（含擴充 A）、相容表意文字、韓文、全形符號。 */
const CJK = /[　-〿぀-ヿ㐀-䶿一-鿿豈-﫿가-힯＀-￯]/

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
export async function checkpoint(page: Page, info: TestInfo, step: string, tag: string, part?: Locator) {
  const hits = await cjkOnPage(page)
  expect(hits, `英文模式「${step}」頁有中日韓字元`).toEqual([])
  if (!SHOTS) return
  const path = info.outputPath(`slice-${step}-${tag}.png`)
  if (part) return void (await part.screenshot({ path }))
  // 捲過的頁面直接截整頁，固定在上方的標題列會印在頁面中間
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path, fullPage: true })
}

/** 影片：session 的 video_url 指到的端點回上傳的那支（支援 Range，影片才能跳）。 */
export async function serveVideo(page: Page, file: string) {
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
