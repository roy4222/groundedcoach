/** 檢查頁（X17）的純函式：不碰瀏覽器 API，vitest 直接測。 */

/** 依序試這些格式；mp4 放前面，因為後端與 iOS 都吃 mp4。 */
export const MIME_CANDIDATES = [
  'video/mp4;codecs=avc1',
  'video/mp4;codecs=avc1.42E01E',
  'video/mp4;codecs=hvc1',
  'video/mp4',
  'video/webm;codecs=vp9',
  'video/webm;codecs=vp8',
  'video/webm;codecs=h264',
  'video/webm',
]

function safe(isSupported: (type: string) => boolean, type: string): boolean {
  try {
    return isSupported(type)
  } catch {
    return false
  }
}

/** 候選清單裡支援的格式（照清單順序）；isSupported 丟錯當不支援。 */
export function supportedMimes(isSupported: (type: string) => boolean): string[] {
  return MIME_CANDIDATES.filter((t) => safe(isSupported, t))
}

/** 錄影要指定的格式：第一個支援的 mp4，沒有就第一個支援的；全不支援回 ''（交給瀏覽器預設）。 */
export function pickMime(isSupported: (type: string) => boolean): string {
  const ok = supportedMimes(isSupported)
  return ok.find((t) => t.startsWith('video/mp4')) ?? ok[0] ?? ''
}

export function orientationOf(width: number, height: number): 'portrait' | 'landscape' | 'square' | null {
  if (!(width > 0 && height > 0)) return null
  return width === height ? 'square' : width > height ? 'landscape' : 'portrait'
}

/** 8-bit 單聲道 WAV（hz=0 是靜音）。用來測「播一段聲音」會不會打斷相機，也拿來在點擊時解鎖 iOS 的播放。 */
export function toneWav(seconds: number, hz: number, rate = 8000): Uint8Array<ArrayBuffer> {
  const n = Math.round(seconds * rate)
  const wav = new Uint8Array(44 + n)
  const view = new DataView(wav.buffer)
  const ascii = (at: number, s: string) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)))
  ascii(0, 'RIFF')
  view.setUint32(4, 36 + n, true)
  ascii(8, 'WAVE')
  ascii(12, 'fmt ')
  view.setUint32(16, 16, true) // fmt chunk size
  view.setUint16(20, 1, true) // PCM
  view.setUint16(22, 1, true) // mono
  view.setUint32(24, rate, true)
  view.setUint32(28, rate, true) // byte rate
  view.setUint16(32, 1, true) // block align
  view.setUint16(34, 8, true) // bits per sample
  ascii(36, 'data')
  view.setUint32(40, n, true)
  for (let i = 0; i < n; i++) wav[44 + i] = 128 + Math.round(100 * Math.sin((2 * Math.PI * hz * i) / rate))
  return wav
}

/**
 * 相機有沒有撐過去：途中沒有 mute／ended、軌還是 live、之後 1 秒還有畫面。
 * mute 後又 unmute 也算被打斷（中間那段沒畫面，計次會漏）。
 */
export type TrackEvent = { type: string; atS: number }
export function cameraVerdict(s: { events: TrackEvent[]; readyStateAfter: string; framesAfter1s: number }): boolean {
  return !s.events.some((e) => e.type === 'mute' || e.type === 'ended') && s.readyStateAfter === 'live' && s.framesAfter1s > 0
}

const isMp4 = (t: unknown) => typeof t === 'string' && t.startsWith('video/mp4')

/**
 * 畫面上的燈號（app/Status 的三種），和 RESULT.md 的「過／不過」一致：
 * - 還沒跑回 null；不支援＝無法判斷；檢查本身失敗＝要改。
 * - 要改：相機被打斷、螢幕喚醒被拒、影片解不開、錄不出 mp4（錄影流程假設 mp4）。
 * - 無法判斷：聲音或語音沒播完（沒出聲，相機沒停也不代表沒事）。
 */
export function kindOf(r: { status: string } & Record<string, unknown>): 'ok' | 'fix' | 'unknown' | null {
  if (r.status === 'pending') return null
  if (r.status === 'unsupported') return 'unknown'
  if (r.status !== 'ok') return 'fix'
  if (r.cameraKeptRunning === false || r.granted === false || r.decodable === false) return 'fix'
  if ('blobType' in r && !isMp4(r.blobType)) return 'fix'
  if (Array.isArray(r.supported) && !r.supported.some(isMp4)) return 'fix'
  if (('audio' in r && r.audio !== 'end') || ('speech' in r && r.speech !== 'end')) return 'unknown'
  return 'ok'
}
