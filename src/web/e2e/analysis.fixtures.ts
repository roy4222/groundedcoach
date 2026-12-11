/// <reference lib="dom" />
import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, renameSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, type Page } from '@playwright/test'

/**
 * 分析畫面 e2e 的共用資料：讀合約範例檔（contracts/fixtures/），用 page.route 回給畫面。
 * 每支測試拿一份新的深拷貝，可以自己改（加指標、改單位、把角度改成 null），程式不用改。
 *
 * C1 的 session 範例（21 秒、7 下）和 series 範例（13.5 秒、6 下）時間對不上（已在 ROY-676 問 PM）：
 * 這裡把 session 每一下的起訖、關鍵幀時間、總長對到 series，第 7 下（沒計入）放在 series 第 6 下之後。
 */
const FIXTURES = fileURLToPath(new URL('../../../contracts/fixtures/', import.meta.url))
const read = (path: string) => JSON.parse(readFileSync(join(FIXTURES, path), 'utf8'))

/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON，測試會隨意改 */
export type Data = { session: any; series: any; report: any | null; catalog: any }

export const SESSION_ID = 'demo-bicep-0001'

export function makeData(): Data {
  const session = read('session/bicep_curl.json')
  const series = read('series/bicep_curl_6reps.json')
  const report = read('report/all_verified.json')
  const catalog = read('catalog/exercises.json')
  const byRep = new Map(series.reps.map((r: any) => [r.rep, r]))
  const last = series.reps[series.reps.length - 1]
  for (const rep of session.reps) {
    const s: any = byRep.get(rep.rep)
    if (s) Object.assign(rep, { t_start: s.t_start, t_end: s.t_end })
    else Object.assign(rep, { t_start: last.t_end + 0.15, t_end: series.duration_sec - 0.1 })
  }
  for (const kf of session.keyframes) {
    const s: any = byRep.get(kf.rep)
    if (s?.key_times[kf.role] != null) kf.t_sec = s.key_times[kf.role]
  }
  session.summary.duration_sec = series.duration_sec
  session.set_bounds = { ...session.set_bounds, t_start: series.reps[0].t_start, t_end: last.t_end }
  return { session, series, report, catalog }
}

/** 這一組第 n 下（session 的 reps）。 */
export const rep = (data: Data, n: number) => data.session.reps.find((r: any) => r.rep === n)

/** 範例檔裡最接近 t 的那一幀。 */
export function nearestFrame(series: any, t: number) {
  return series.frames.reduce((best: any, f: any) => (Math.abs(f.t_sec - t) < Math.abs(best.t_sec - t) ? f : best))
}

/** 畫面上的數字格式（跟 format.ts 同規則：度數最多一位小數）。 */
export const deg = (v: number) => `${Number(v.toFixed(1))}°`

/**
 * Playwright 自帶的 ffmpeg（`npx playwright install chromium` 會一起裝，CI 也有）。
 * 這個版本只吃 JPEG（image2pipe＋mjpeg，從 pipe:0 讀）、只輸出 VP9 的 webm。
 */
function bundledFfmpeg(): string {
  const { registry } = createRequire(import.meta.url)('playwright-core/lib/coreBundle')
  const path: string | undefined = registry?.registry?.findExecutable?.('ffmpeg')?.executablePath?.()
  if (!path || !existsSync(path)) throw new Error('找不到 Playwright 自帶的 ffmpeg：先跑 npx playwright install chromium')
  return path
}

const VIDEO_FPS = 15

/**
 * 測試影片：合成的彩條＋走動的直條＋幀號（不進 repo：公開前掃描擋影片副檔名）；長度＝series 的長度。
 * 每一幀在這個分頁的 canvas 畫好轉 JPEG，再給 Playwright 自帶的 ffmpeg 壓成 webm，不需要系統裝 ffmpeg。
 * 先寫暫存檔再改名：兩個 worker 同時產生時，不會讀到寫一半的檔。
 */
export async function testVideo(page: Page, durationSec: number): Promise<string> {
  const dir = join(tmpdir(), 'gc-e2e')
  mkdirSync(dir, { recursive: true })
  const out = join(dir, `analysis-${durationSec}s-v2.webm`)
  if (existsSync(out)) return out
  const frames = await page.evaluate(
    ({ count, fps }) => {
      const canvas = document.createElement('canvas')
      canvas.width = 240
      canvas.height = 320
      const g = canvas.getContext('2d')!
      const bars = ['#c0c0c0', '#c0c000', '#00c0c0', '#00c000', '#c000c0', '#c00000', '#0000c0']
      const urls: string[] = []
      for (let i = 0; i < count; i++) {
        bars.forEach((c, k) => {
          g.fillStyle = c
          g.fillRect((k * 240) / bars.length, 0, 240 / bars.length + 1, 320)
        })
        g.fillStyle = '#ffffff'
        g.fillRect(((i * 4) % 240) - 4, 0, 8, 320)
        g.fillStyle = '#000000'
        g.fillRect(0, 280, 240, 40)
        g.fillStyle = '#ffffff'
        g.font = '24px monospace'
        g.fillText(`${(i / fps).toFixed(2)}s #${i}`, 8, 308)
        urls.push(canvas.toDataURL('image/jpeg', 0.8).slice('data:image/jpeg;base64,'.length))
      }
      return urls
    },
    { count: Math.ceil(durationSec * VIDEO_FPS), fps: VIDEO_FPS },
  )
  const tmp = join(dir, `analysis-${durationSec}s-${process.pid}-${Date.now()}.tmp.webm`)
  const r = spawnSync(
    bundledFfmpeg(),
    ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(VIDEO_FPS), '-c:v', 'mjpeg', '-i', 'pipe:0',
     '-an', '-c:v', 'libvpx-vp9', '-deadline', 'realtime', '-speed', '8', '-b:v', '300k', '-g', String(VIDEO_FPS),
     '-f', 'webm', tmp],
    { input: Buffer.concat(frames.map((b) => Buffer.from(b, 'base64'))), stdio: ['pipe', 'inherit', 'inherit'] },
  )
  if (r.error || r.status !== 0) throw new Error(`產生測試影片失敗：${r.error?.message ?? `ffmpeg 結束碼 ${r.status}`}`)
  renameSync(tmp, out)
  return out
}

const KEYFRAME_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="64"><rect width="48" height="64" fill="#8a9"/></svg>'

/** 把 /api/* 接到這份資料。video: true 時 session 帶 video_url，影片支援 Range。 */
export async function mockApi(page: Page, data: Data, opts: { video?: boolean } = {}) {
  const videoPath = opts.video ? await testVideo(page, data.series.duration_sec) : null
  const base = `/api/sessions/${SESSION_ID}`
  // 只接路徑以 /api/ 開頭的請求（`**/api/**` 會把 /src/lib/api/*.ts 這些模組也攔下來）
  await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
    const url = new URL(route.request().url())
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    switch (url.pathname) {
      case base:
        return json({ ...data.session, media: { video_url: videoPath ? `${base}/video` : null, expires_at: null } })
      case `${base}/series`:
        return json(data.series)
      case `${base}/report`:
        return data.report ? json(data.report) : json({ error: { code: 'not_found', message: 'report not ready' } }, 404)
      case '/api/exercises':
        return json(data.catalog)
      case `${base}/video`: {
        if (!videoPath) return json({ error: { code: 'not_found', message: 'no video' } }, 404)
        const buf = readFileSync(videoPath)
        const m = /bytes=(\d+)-(\d*)/.exec(route.request().headers().range ?? '')
        if (!m) return route.fulfill({ status: 200, body: buf, headers: { 'content-type': 'video/webm', 'accept-ranges': 'bytes' } })
        const start = Number(m[1])
        const end = m[2] ? Math.min(Number(m[2]), buf.length - 1) : buf.length - 1
        return route.fulfill({
          status: 206,
          body: buf.subarray(start, end + 1),
          headers: { 'content-type': 'video/webm', 'accept-ranges': 'bytes', 'content-range': `bytes ${start}-${end}/${buf.length}` },
        })
      }
    }
    if (url.pathname.startsWith(`${base}/keyframes/`))
      return route.fulfill({ status: 200, body: KEYFRAME_SVG, headers: { 'content-type': 'image/svg+xml' } })
    return json({ error: { code: 'not_found', message: `e2e mock 沒有 ${url.pathname}` } }, 404)
  })
}

/** 收集頁面錯誤（不報錯＝這裡是空的）。 */
export function collectErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  return errors
}

export async function openAnalysis(page: Page) {
  await page.goto(`/report/${SESSION_ID}`)
  await expect(page.getByTestId('analysis')).toBeVisible()
}

/** 畫面上的播放時間（以影片為準；沒影片時是內部時鐘）。 */
export const playheadT = (page: Page) =>
  page.getByTestId('video-stage').evaluate((el) => Number((el as HTMLElement).dataset.t))

/** 等影片可以播（有影片時）。 */
export async function videoReady(page: Page) {
  await expect.poll(() => page.getByTestId('video').evaluate((v) => (v as HTMLVideoElement).readyState)).toBeGreaterThanOrEqual(2)
}

/** 直接把影片拖到 t（等 seeked），回傳影片實際停的時間。 */
export async function seekVideo(page: Page, t: number): Promise<number> {
  return page.getByTestId('video').evaluate(
    (v, t) =>
      new Promise<number>((resolve) => {
        const video = v as HTMLVideoElement
        video.pause()
        video.addEventListener('seeked', () => requestAnimationFrame(() => requestAnimationFrame(() => resolve(video.currentTime))), { once: true })
        video.currentTime = t
      }),
    t,
  )
}

/** 用控制列的拖曳條拖到 t。 */
export async function scrubTo(page: Page, t: number) {
  await page.getByRole('slider', { name: /seek|拖曳/i }).fill(String(t))
}

export const videoTime = (page: Page) => page.getByTestId('video').evaluate((v) => (v as HTMLVideoElement).currentTime)
