/// <reference lib="dom" />
/**
 * e2e 用的測試影片：程式產生的測試圖樣（彩條＋格數，不放真人），寫到 `e2e/assets/.gen/`（不進 repo，公開前掃描擋影片）。
 * 做法：測試用的瀏覽器在 canvas 畫每一格、轉成 JPEG，交給 ffmpeg 編成 WebM（VP9）。
 * - 用 WebM：Playwright 的 Chromium 沒有 H.264 解碼器，mp4 讀不出長度。
 * - ffmpeg：先找系統的；沒有就用 `npx playwright install chromium` 附帶的精簡版（有 image2pipe、mjpeg、VP9、webm，
 *   CI 的 ubuntu-latest 不一定有系統 ffmpeg）。`E2E_FFMPEG=<路徑>` 可指定。
 * 已經產生過就沿用；兩個都找不到直接丟錯（守門測試不能靜默跳過）。
 */
import { spawnSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, readdirSync, renameSync, rmSync, statSync, truncateSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { chromium, type Browser } from '@playwright/test'

const DIR = join(import.meta.dirname, '.gen')

export type Assets = {
  /** 5 秒、幾十 KB：合規 */
  ok: string
  /** 65 秒：超過 60 秒的長度上限，檔案很小 */
  long: string
  /** 開頭是合規的 5 秒影片，後面補零到 96,000,000 位元組：超過 95 MB 的大小上限（真的這麼大，不是把上限調小） */
  big: string
  /** 1 MB 的零：瀏覽器讀不出長度 */
  unreadable: string
}

export const BIG_BYTES = 96_000_000

export function findFfmpeg(): string {
  const env = process.env.E2E_FFMPEG
  if (env) return env
  const sys = spawnSync('ffmpeg', ['-version'], { stdio: 'ignore' })
  if (!sys.error && sys.status === 0) return 'ffmpeg'
  // Playwright 的瀏覽器資料夾：…/ms-playwright/chromium-<版>/…；ffmpeg 在同一層的 ffmpeg-<版>/
  for (let dir = dirname(chromium.executablePath()); dir !== dirname(dir); dir = dirname(dir)) {
    const hit = existsSync(dir) ? readdirSync(dir).find((n) => /^ffmpeg-\d+$/.test(n)) : undefined
    if (!hit) continue
    for (const exe of ['ffmpeg-linux', 'ffmpeg-mac', 'ffmpeg-win64.exe']) if (existsSync(join(dir, hit, exe))) return join(dir, hit, exe)
  }
  throw new Error('找不到 ffmpeg：裝系統的 ffmpeg，或先跑 npx playwright install chromium（會附帶一個）')
}

/** 在瀏覽器畫 n 格測試圖樣（彩條＋格數），回傳接在一起的 JPEG。 */
async function frames(browser: Browser, n: number): Promise<Buffer> {
  const page = await browser.newPage()
  try {
    const list = await page.evaluate((count) => {
      const canvas = document.createElement('canvas')
      canvas.width = 160
      canvas.height = 120
      const g = canvas.getContext('2d')!
      const bars = ['#c0c0c0', '#c0c000', '#00c0c0', '#00c000', '#c000c0', '#c00000', '#0000c0']
      const out: string[] = []
      for (let i = 0; i < count; i++) {
        bars.forEach((color, k) => {
          g.fillStyle = color
          g.fillRect((k * 160) / 7, 0, 160 / 7 + 1, 90)
        })
        g.fillStyle = '#000'
        g.fillRect(0, 90, 160, 30)
        g.fillStyle = '#fff'
        g.font = '20px monospace'
        g.fillText(`#${i}`, 8, 112)
        out.push(canvas.toDataURL('image/jpeg', 0.8).split(',')[1]!)
      }
      return out
    }, n)
    return Buffer.concat(list.map((b) => Buffer.from(b, 'base64')))
  } finally {
    await page.close()
  }
}

async function pattern(browser: Browser, ffmpeg: string, out: string, sec: number, fps: number) {
  if (existsSync(out)) return
  // Playwright 附帶的 ffmpeg 沒有 pipe 協定：先把 JPEG 寫成暫存檔再讀
  const jpegs = tmp(out, '.mjpeg')
  const video = tmp(out, '.webm')
  writeFileSync(jpegs, await frames(browser, Math.round(sec * fps)))
  const r = spawnSync(
    ffmpeg,
    ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-c:v', 'mjpeg', '-framerate', String(fps), '-i', jpegs,
     '-c:v', 'libvpx-vp9', '-b:v', '64k', '-pix_fmt', 'yuv420p', video],
    { stdio: 'inherit' },
  )
  rmSync(jpegs, { force: true })
  if (r.error || r.status !== 0 || !existsSync(video))
    throw new Error(`產生不了測試影片 ${out}（${ffmpeg}）：${r.error ? String(r.error) : `結束碼 ${r.status}`}`)
  renameSync(video, out)
}

/** 每個程序自己的暫存檔名：兩個 worker 同時產生時不互相覆蓋，寫完再 rename（原子）。 */
const tmp = (out: string, ext: string) => `${out}.${process.pid}.tmp${ext}`

export async function ensureAssets(browser: Browser): Promise<Assets> {
  mkdirSync(DIR, { recursive: true })
  const a: Assets = {
    ok: join(DIR, 'pattern-5s.webm'),
    long: join(DIR, 'pattern-65s.webm'),
    big: join(DIR, 'pattern-96mb.webm'),
    unreadable: join(DIR, 'zeros-1mb.mp4'),
  }
  if (!existsSync(a.ok) || !existsSync(a.long)) {
    const ffmpeg = findFfmpeg()
    await pattern(browser, ffmpeg, a.ok, 5, 10)
    await pattern(browser, ffmpeg, a.long, 65, 2)
  }
  if (!existsSync(a.big) || statSync(a.big).size !== BIG_BYTES) {
    const t = tmp(a.big, '')
    copyFileSync(a.ok, t)
    truncateSync(t, BIG_BYTES)
    renameSync(t, a.big)
  }
  if (!existsSync(a.unreadable)) {
    const t = tmp(a.unreadable, '')
    writeFileSync(t, new Uint8Array(1_000_000))
    renameSync(t, a.unreadable)
  }
  return a
}
