/**
 * 鏡頭與影片來源：在 video 元素上逐幀跑 MediaPipe（landmarker.ts），推 `PoseFrame`（介面見 source.ts）。
 * - video：呼叫端可以給自己的（例：Stage 的 videoRef），沒給就自己建一個；兩種來源都有 `video`，鏡頭另有 `stream`。
 *   鏡頭會設 `video.srcObject`；影片有給 `src` 才設 `video.src`（每次 start 從頭播），沒給就播元素上原本的片。
 * - 逐幀用 requestVideoFrameCallback（Chrome 83、Safari 15.4、Firefox 132 起都有），每個新畫面一次。
 *   這只是來源內部取幀的方式，對外仍是 PoseSource 的推送。
 * - 時間：影片用畫面的影片時間，倒回去（循環、拖回前面）就清空平滑與統計、呼叫 onReset 再推；鏡頭用 start 後經過的秒數。
 * - One Euro 平滑（oneEuro.ts）預設開，`smoothing: false` 關掉。模型預設 full。
 * - start 才要鏡頭權限、才載模型（兩件同時做）；stop 關掉鏡頭（或暫停影片）並釋放模型。
 * - start 等待中被 stop（例：React StrictMode 掛兩次）：那次 start 安靜 resolve、不推幀，也不碰後來的 start。
 */
import type { PoseFrame } from '../types'
import { loadPoseDetector, type ModelSize, type PoseDetector } from './landmarker'
import { PoseSmoother } from './oneEuro'
import { rateMeter, type PoseSource, type PoseSourceEvents } from './source'

export type MediaPoseOptions = {
  video?: HTMLVideoElement
  model?: ModelSize
  smoothing?: boolean
  /** 換掉 MediaPipe（測試用） */
  loadDetector?: (model: ModelSize) => Promise<PoseDetector>
}
export type VideoSourceOptions = MediaPoseOptions & { src?: string | Blob; loop?: boolean }
export type CameraSourceOptions = MediaPoseOptions & { constraints?: MediaStreamConstraints }

export type VideoPoseSource = PoseSource & { readonly video: HTMLVideoElement }
export type CameraPoseSource = VideoPoseSource & { readonly stream: MediaStream | null }

/** 即時模式預設：前鏡頭（人看著螢幕）、1280×720、不收音。 */
export const LIVE_CAMERA_CONSTRAINTS = {
  audio: false,
  video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 720 } },
} as const satisfies MediaStreamConstraints

/** 開、關媒體。`open` 等完非同步的步驟要先看 `alive()`：已經被 stop 就收掉自己開的，不動共用狀態。`close` 要能重複呼叫。 */
type Media = { open(alive: () => boolean): Promise<void>; close(): void }

export function createVideoSource(opts: VideoSourceOptions = {}): VideoPoseSource {
  const video = opts.video ?? document.createElement('video')
  let objectUrl: string | null = null
  const base = mediaPoseSource(video, opts, 'media', {
    async open() {
      Object.assign(video, { muted: true, playsInline: true })
      if (opts.loop !== undefined) video.loop = opts.loop
      if (opts.src !== undefined) {
        objectUrl = typeof opts.src === 'string' ? null : URL.createObjectURL(opts.src)
        video.src = objectUrl ?? (opts.src as string)
      }
      await video.play()
    },
    close() {
      video.pause()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
      objectUrl = null
    },
  })
  return { ...base, video }
}

export function createCameraSource(opts: CameraSourceOptions = {}): CameraPoseSource {
  const video = opts.video ?? document.createElement('video')
  let stream: MediaStream | null = null
  const base = mediaPoseSource(video, opts, 'wall', {
    async open(alive) {
      const s = await navigator.mediaDevices.getUserMedia(opts.constraints ?? LIVE_CAMERA_CONSTRAINTS)
      if (!alive()) return s.getTracks().forEach((t) => t.stop())
      stream = s
      Object.assign(video, { muted: true, playsInline: true })
      video.srcObject = s
      await video.play()
    },
    close() {
      stream?.getTracks().forEach((t) => t.stop())
      if (stream && video.srcObject === stream) video.srcObject = null
      stream = null
    },
  })
  return {
    ...base,
    video,
    get stream() {
      return stream
    },
  }
}

/** 鏡頭和影片共用：開媒體＋載模型 → 逐幀推論 → 平滑 → 推出去。 */
function mediaPoseSource(video: HTMLVideoElement, opts: MediaPoseOptions, clock: 'media' | 'wall', media: Media): PoseSource {
  const meter = rateMeter()
  const smoother = new PoseSmoother()
  let detector: PoseDetector | null = null
  let cancel = () => {}
  let run = 0

  const stop = () => {
    run++
    cancel()
    cancel = () => {}
    detector?.close()
    detector = null
    media.close()
    meter.reset()
    smoother.reset()
  }

  const start = async (onFrame: (frame: PoseFrame) => void, events: PoseSourceEvents = {}) => {
    stop()
    const my = run
    const alive = () => my === run
    const [loaded, opened] = await Promise.allSettled([(opts.loadDetector ?? loadPoseDetector)(opts.model ?? 'full'), media.open(alive)])
    if (!alive() || loaded.status === 'rejected' || opened.status === 'rejected') {
      if (loaded.status === 'fulfilled') loaded.value.close()
      if (!alive()) return
      stop()
      throw opened.status === 'rejected' ? opened.reason : (loaded as PromiseRejectedResult).reason
    }
    const d = (detector = loaded.value)
    const t0 = performance.now()
    let last = -Infinity
    let id = 0
    const onVideoFrame: VideoFrameRequestCallback = (_now, meta) => {
      if (!alive()) return
      id = video.requestVideoFrameCallback(onVideoFrame)
      if (video.readyState < 2 || !video.videoWidth) return
      const now = performance.now()
      const t = clock === 'media' ? meta.mediaTime : (now - t0) / 1000
      if (t === last) return
      if (t < last) {
        smoother.reset()
        meter.reset()
        events.onReset?.()
        if (!alive()) return
      }
      last = t
      let frame: PoseFrame
      try {
        frame = { t, p: d.detect(video, now) }
      } catch (error) {
        stop()
        return events.onError?.(error)
      }
      meter.tick(performance.now() - now)
      onFrame(opts.smoothing === false ? frame : smoother.apply(frame))
    }
    const onEnded = () => alive() && events.onEnd?.()
    id = video.requestVideoFrameCallback(onVideoFrame)
    video.addEventListener('ended', onEnded)
    cancel = () => {
      video.cancelVideoFrameCallback(id)
      video.removeEventListener('ended', onEnded)
    }
  }

  return {
    start,
    stop,
    stats: () => (detector ? { ...meter.read(), delegate: detector.delegate } : meter.read()),
    size: () => (video.videoWidth && video.videoHeight ? { w: video.videoWidth, h: video.videoHeight } : null),
  }
}
