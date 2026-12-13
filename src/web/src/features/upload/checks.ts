import type { z } from 'zod'
import type { Limits as LimitsSchema } from '@contracts/limits'
import { api } from '@/lib/api/client'
import { ApiError, ContractError } from '@/lib/api/errors'

export type Limits = z.output<typeof LimitsSchema>

/** `/api/limits` 讀不到時用的值：跟 C1c 的 mock（fixtures/limits/default.json）同一組。 */
export const DEFAULT_LIMITS: Limits = Object.freeze({
  max_bytes: 95_000_000,
  max_duration_sec: 60,
  accepted_types: ['video/mp4', 'video/quicktime', 'video/webm'],
})

/** 讀上傳限制；讀不到（連不上、格式不合）就用預設值，fallback＝true。 */
export async function loadLimits(signal?: AbortSignal): Promise<{ limits: Limits; fallback: boolean }> {
  try {
    return { limits: await api.get<Limits>('/api/limits', { signal }), fallback: false }
  } catch (error) {
    if (signal?.aborted) throw error
    return { limits: DEFAULT_LIMITS, fallback: true }
  }
}

/** 上傳前擋下的原因。 */
export type Problem =
  | { kind: 'too_large'; bytes: number; max: number }
  | { kind: 'too_long'; sec: number; max: number }
  | { kind: 'bad_type'; type: string; accepted: string[] }
  | { kind: 'no_consent' }

/**
 * 上傳前的守門：大小、長度、類型、同意。回傳全部不合的地方（空陣列＝可以送）。
 * durationSec 是 null＝讀不出長度（例：瀏覽器不解 HEVC），只檢查大小，由畫面提示。
 * 類型是空字串（有些瀏覽器不給）就不擋，交給後端。
 */
export function checkClip(
  clip: { size: number; type: string },
  durationSec: number | null,
  consent: boolean,
  limits: Limits,
): Problem[] {
  const problems: Problem[] = []
  if (clip.size > limits.max_bytes) problems.push({ kind: 'too_large', bytes: clip.size, max: limits.max_bytes })
  if (durationSec !== null && durationSec > limits.max_duration_sec)
    problems.push({ kind: 'too_long', sec: durationSec, max: limits.max_duration_sec })
  if (clip.type !== '' && !limits.accepted_types.includes(clip.type))
    problems.push({ kind: 'bad_type', type: clip.type, accepted: limits.accepted_types })
  if (!consent) problems.push({ kind: 'no_consent' })
  return problems
}

/**
 * 位元組 → MB（十進位，跟合約的 max_bytes 一致）：95000000 → "95"，96123456 → "96.1"。
 * round＝'up' 時無條件進位到一位小數（超過上限的值不會顯示成跟上限一樣：95020000 → "95.1"）。
 */
export function formatMB(bytes: number, round: Round = 'nearest'): string {
  return oneDecimal(bytes / 1_000_000, round)
}

/** 選到的檔案大小：不到 1 MB 用 KB（40123 → "40 KB"），其他用 MB（5200000 → "5.2 MB"）。 */
export function formatSize(bytes: number): string {
  return bytes < 1_000_000 ? `${Math.max(1, Math.round(bytes / 1000))} KB` : `${formatMB(bytes)} MB`
}

/** 秒數：60 → "60"，65.04 → "65.0"；round＝'up' 時 60.03 → "60.1"。 */
export function formatSec(sec: number, round: Round = 'nearest'): string {
  return oneDecimal(sec, round)
}

type Round = 'nearest' | 'up'

function oneDecimal(x: number, round: Round): string {
  if (Number.isInteger(x)) return String(x)
  // 減一點點再進位：擋掉 95.1 存成 95.10000000000001 這種浮點誤差
  return (round === 'up' ? Math.ceil(x * 10 - 1e-9) / 10 : x).toFixed(1)
}

/**
 * 用 `<video>` 讀影片長度（秒）。讀不出來（解不了的編碼、壞檔、逾時）回 null。
 * 瀏覽器錄的 WebM（MediaRecorder，D8a6 交棒的影片）檔頭沒寫長度，duration 先是 Infinity：
 * 跳到很後面，瀏覽器掃到檔尾才會更新成真的長度。
 * 不加 `capture`、不播放；讀完就釋放 object URL。
 */
export function readDuration(blob: Blob, timeoutMs = 5000): Promise<number | null> {
  return new Promise((resolve) => {
    const video = document.createElement('video')
    const url = URL.createObjectURL(blob)
    let timer: ReturnType<typeof setTimeout> | undefined
    let settled = false
    const finish = (value: number | null) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      video.onloadedmetadata = video.ondurationchange = video.onerror = null
      video.removeAttribute('src')
      video.load()
      URL.revokeObjectURL(url)
      resolve(value)
    }
    const usable = (d: number) => Number.isFinite(d) && d > 0
    video.preload = 'metadata'
    video.muted = true
    video.onloadedmetadata = () => {
      if (video.duration !== Infinity) return finish(usable(video.duration) ? video.duration : null)
      video.ondurationchange = () => {
        if (usable(video.duration)) finish(video.duration)
      }
      video.currentTime = Number.MAX_SAFE_INTEGER
    }
    video.onerror = () => finish(null)
    timer = setTimeout(() => finish(null), timeoutMs)
    video.src = url
  })
}

/** 上傳失敗的原因（畫面依 kind 選字串）。 */
export type UploadFailure =
  | { kind: 'too_large' }
  | { kind: 'rate_limited' }
  | { kind: 'too_long' }
  | { kind: 'unsupported_codec' }
  | { kind: 'not_a_video' }
  | { kind: 'decode_failed' }
  | { kind: 'unauthorized' }
  | { kind: 'unreachable' }
  | { kind: 'contract'; detail: string }
  | { kind: 'other'; detail: string }

/**
 * 算「連不上」的錯誤代碼：client 的 `unreachable`、代理層的 502／503／504、Cloudflare 的 520–524
 * （Pi 離線或太慢時回 HTML，不是我們的錯誤格式）。跟分析中畫面（features/job/status.ts）同一張表；
 * 畫面之間不互相 import，由 checks.test.ts 比對兩張表一致。
 */
export const UNREACHABLE_CODES: ReadonlySet<string> = new Set([
  'unreachable',
  'http_502',
  'http_503',
  'http_504',
  'http_520',
  'http_521',
  'http_522',
  'http_523',
  'http_524',
])

/** 後端（或代理層）回的錯 → 畫面要顯示的原因。代碼照 C1c 的 `contracts/src/errors.ts`。 */
export function uploadFailure(error: unknown): UploadFailure {
  if (error instanceof ContractError) return { kind: 'contract', detail: error.message }
  if (!(error instanceof ApiError)) return { kind: 'other', detail: String(error) }
  if (UNREACHABLE_CODES.has(error.code)) return { kind: 'unreachable' }
  switch (error.code) {
    case 'too_large':
    case 'http_413': // Cloudflare 代理層擋下時回的是 HTML，不是我們的錯誤格式
      return { kind: 'too_large' }
    case 'rate_limited':
    case 'http_429':
      return { kind: 'rate_limited' }
    case 'video_too_long':
      return { kind: 'too_long' }
    case 'unsupported_codec':
    case 'not_a_video':
    case 'decode_failed':
    case 'unauthorized':
      return { kind: error.code }
    default:
      return { kind: 'other', detail: `${error.code}: ${error.message}` }
  }
}

/** 同一支影片再送一次有機會成功的失敗（連不上、太頻繁、格式回錯、其他）；檔案本身的問題要換一支。 */
export function canRetrySame(f: UploadFailure): boolean {
  return f.kind === 'unreachable' || f.kind === 'rate_limited' || f.kind === 'contract' || f.kind === 'other'
}

/** 進度清單要列的步驟：跳過的不列（例：沒開的 System 1 對照）。 */
export function visibleStages<S extends { state: string }>(stages: readonly S[]): S[] {
  return stages.filter((s) => s.state !== 'skipped')
}

/** 步驟耗時：毫秒 → 秒（一位小數）；沒量到（null）回 null。820 → "0.8"，9650 → "9.7"。 */
export function stageSec(ms: number | null): string | null {
  return ms === null ? null : (ms / 1000).toFixed(1)
}

/** 代入字串裡的 `{名字}`。 */
export function fill(template: string, vars: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (m, key: string) => (key in vars ? String(vars[key]) : m))
}

const TYPE_LABEL: Record<string, string> = { 'video/quicktime': 'MOV', 'video/webm': 'WebM', 'video/mp4': 'MP4' }

/** MIME 類型 → 給人看的名字：video/quicktime → MOV。 */
export function typeLabel(type: string): string {
  return TYPE_LABEL[type] ?? type.replace(/^video\//, '').toUpperCase()
}
