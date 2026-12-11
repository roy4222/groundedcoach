/**
 * e2e 用的測試影片：用 ffmpeg 的 testsrc 產生彩條＋計時的測試圖樣（不放真人），寫到 `e2e/assets/.gen/`（不進 repo）。
 * 用 WebM（VP8）：Playwright 的 Chromium 沒有 H.264 解碼器，mp4 讀不出長度。
 * 已經產生過就沿用；沒有 ffmpeg 直接丟錯（守門測試不能靜默跳過）。
 */
import { spawnSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, statSync, truncateSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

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

function pattern(out: string, sec: number, fps: number) {
  if (existsSync(out)) return
  const r = spawnSync(
    'ffmpeg',
    ['-y', '-loglevel', 'error', '-f', 'lavfi', '-i', `testsrc=duration=${sec}:size=160x120:rate=${fps}`,
     '-c:v', 'libvpx', '-b:v', '64k', '-pix_fmt', 'yuv420p', out],
    { stdio: 'inherit' },
  )
  if (r.error || r.status !== 0 || !existsSync(out))
    throw new Error(`產生不了測試影片 ${out}：${r.error ? '找不到 ffmpeg（要先裝）' : `ffmpeg 結束碼 ${r.status}`}`)
}

export function ensureAssets(): Assets {
  mkdirSync(DIR, { recursive: true })
  const a: Assets = {
    ok: join(DIR, 'pattern-5s.webm'),
    long: join(DIR, 'pattern-65s.webm'),
    big: join(DIR, 'pattern-96mb.webm'),
    unreadable: join(DIR, 'zeros-1mb.mp4'),
  }
  pattern(a.ok, 5, 10)
  pattern(a.long, 65, 2)
  if (!existsSync(a.big) || statSync(a.big).size !== BIG_BYTES) {
    copyFileSync(a.ok, a.big)
    truncateSync(a.big, BIG_BYTES)
  }
  if (!existsSync(a.unreadable)) writeFileSync(a.unreadable, new Uint8Array(1_000_000))
  return a
}
