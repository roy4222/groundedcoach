/**
 * 相機與錄影的共用設定（頁面內錄影用；D8d1 即時模式也重用）。不碰 React，方便單元測試。
 * 真手機的格式、方向不在這裡保證：由 X17 的實測表回頭修。
 */

/** 頁面內錄一組：後鏡頭、1280×720、不收音（`audio: false` 由 e2e 攔截 getUserMedia 守門）。 */
export const RECORD_CONSTRAINTS = {
  audio: false,
  video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } },
} as const satisfies MediaStreamConstraints

/** 約 2.5 Mbps：60 秒約 20 MB，遠低於上傳上限。 */
export const VIDEO_BITS_PER_SECOND = 2_500_000

/** MediaRecorder 依序試：mp4（iOS 只錄得出這個）→ webm。 */
export const MIME_CANDIDATES = ['video/mp4', 'video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm'] as const

/** 回第一個瀏覽器支援的格式；都不支援回 null（只能改用選片上傳）。 */
export function pickMimeType(isTypeSupported: (type: string) => boolean): string | null {
  for (const type of MIME_CANDIDATES) {
    try {
      if (isTypeSupported(type)) return type
    } catch {
      // 舊瀏覽器對不認得的字串可能丟錯，當成不支援
    }
  }
  return null
}

/** 錄好的檔名副檔名（上傳時後端看 MIME，檔名只給人看）。 */
export function extensionFor(mimeType: string): string {
  return mimeType.startsWith('video/mp4') ? 'mp4' : 'webm'
}

/**
 * 相機打不開的原因：
 * - denied：使用者或系統拒絕權限
 * - no_camera：找不到相機
 * - busy：相機被別的 App 占用
 * - unsupported：瀏覽器沒有相機 API（或不是 https）
 * - unknown：其他
 */
export type CameraErrorKind = 'denied' | 'no_camera' | 'busy' | 'unsupported' | 'unknown'

export function cameraErrorKind(error: unknown): CameraErrorKind {
  const name = (error as { name?: unknown } | null)?.name
  switch (name) {
    case 'NotAllowedError':
    case 'SecurityError':
    case 'PermissionDeniedError':
      return 'denied'
    case 'NotFoundError':
    case 'DevicesNotFoundError':
    case 'OverconstrainedError':
      return 'no_camera'
    case 'NotReadableError':
    case 'TrackStartError':
    case 'AbortError':
      return 'busy'
    case 'TypeError':
      return 'unsupported'
    default:
      return 'unknown'
  }
}

/** 這個瀏覽器能不能在頁面內錄影；不能就只顯示選片上傳。 */
export function canRecordInPage(g: typeof globalThis = globalThis): boolean {
  return typeof g.MediaRecorder === 'function' && typeof g.navigator?.mediaDevices?.getUserMedia === 'function'
}
