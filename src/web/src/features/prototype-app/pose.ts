/**
 * PROTOTYPE：瀏覽器端即時骨架（MediaPipe Pose Landmarker，WASM＋GPU）。
 * 鏡頭或影片每一幀都跑一次，回 33 點；可選 lite/full/heavy 和 One Euro 平滑，用來比較準確度和速度。
 * 模型檔與 wasm 放在 public/prototype-media（不進 repo）。
 */
import { FilesetResolver, PoseLandmarker } from '@mediapipe/tasks-vision'
import { useEffect, useRef, useState } from 'react'
import type { Frame, Pt } from './live-engine'

export type ModelSize = 'lite' | 'full' | 'heavy'

/** One Euro 濾波：慢的時候多平滑（去抖），快的時候少平滑（不拖影） */
class OneEuro {
  private x: number | null = null
  private dx = 0
  private t = 0
  private minCutoff = 1.2
  private beta = 8
  private dCutoff = 1
  private alpha(cutoff: number, dt: number) {
    const tau = 1 / (2 * Math.PI * cutoff)
    return 1 / (1 + tau / dt)
  }
  filter(v: number, t: number) {
    if (this.x == null) {
      this.x = v
      this.t = t
      return v
    }
    const dt = Math.max(1e-3, t - this.t)
    this.t = t
    const dx = (v - this.x) / dt
    this.dx += this.alpha(this.dCutoff, dt) * (dx - this.dx)
    const cutoff = this.minCutoff + this.beta * Math.abs(this.dx)
    this.x += this.alpha(cutoff, dt) * (v - this.x)
    return this.x
  }
}

let fileset: Awaited<ReturnType<typeof FilesetResolver.forVisionTasks>> | null = null

async function createLandmarker(size: ModelSize) {
  fileset ??= await FilesetResolver.forVisionTasks('/prototype-media/mp-wasm')
  const opts = (delegate: 'GPU' | 'CPU') => ({
    baseOptions: { modelAssetPath: `/prototype-media/pose_landmarker_${size}.task`, delegate },
    runningMode: 'VIDEO' as const,
    numPoses: 1,
  })
  try {
    return { lm: await PoseLandmarker.createFromOptions(fileset, opts('GPU')), delegate: 'GPU' }
  } catch {
    return { lm: await PoseLandmarker.createFromOptions(fileset, opts('CPU')), delegate: 'CPU' }
  }
}

export type PoseStream = {
  frames: React.RefObject<Frame[]>
  latest: Frame | null
  w: number
  h: number
  fps: number
  inferMs: number
  ready: boolean
  delegate: string
  error: string | null
  version: number
  reset: () => void
}

/**
 * video：要跑的影片元素（鏡頭或檔案）。clock：'video' 用影片時間（檔案），'wall' 用真實時間（鏡頭）。
 * 影片倒回去（循環播放）時自動清空，重新累積。
 */
export function usePoseStream(video: HTMLVideoElement | null, opts: { size: ModelSize; smooth: boolean; clock: 'video' | 'wall'; enabled: boolean }): PoseStream {
  const frames = useRef<Frame[]>([])
  const [latest, setLatest] = useState<Frame | null>(null)
  const [stat, setStat] = useState({ fps: 0, inferMs: 0, w: 0, h: 0 })
  const [ready, setReady] = useState(false)
  const [delegate, setDelegate] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [version, setVersion] = useState(0)
  const lmRef = useRef<PoseLandmarker | null>(null)
  const filters = useRef<OneEuro[]>([])

  const reset = () => {
    frames.current = []
    filters.current = []
    setVersion((v) => v + 1)
  }

  useEffect(() => {
    let alive = true
    setReady(false)
    setError(null)
    createLandmarker(opts.size)
      .then(({ lm, delegate: d }) => {
        if (!alive) return lm.close()
        lmRef.current?.close()
        lmRef.current = lm
        setDelegate(d)
        setReady(true)
      })
      .catch((e: Error) => alive && setError(e.message))
    return () => {
      alive = false
    }
  }, [opts.size])

  useEffect(() => {
    if (!video || !opts.enabled) return
    let raf = 0
    let lastVideoT = -1
    let t0 = performance.now()
    let tick = 0
    let count = 0
    let inferSum = 0
    let lastStat = performance.now()
    const loop = () => {
      raf = requestAnimationFrame(loop)
      const lm = lmRef.current
      if (!lm || video.readyState < 2 || !video.videoWidth) return
      const vt = video.currentTime
      if (opts.clock === 'video') {
        if (vt === lastVideoT) return
        if (vt < lastVideoT - 0.5) {
          frames.current = []
          filters.current = []
          setVersion((v) => v + 1)
        }
        lastVideoT = vt
      }
      const now = performance.now()
      if (now <= tick) return
      tick = now
      const s0 = performance.now()
      const res = lm.detectForVideo(video, now)
      const ms = performance.now() - s0
      const t = opts.clock === 'video' ? vt : (now - t0) / 1000
      const raw = res.landmarks?.[0]
      let p: Pt[] | null = null
      if (raw) {
        p = raw.map((q, i): Pt => {
          if (!opts.smooth) return [q.x, q.y, q.visibility ?? 0]
          const fx = (filters.current[i * 2] ??= new OneEuro())
          const fy = (filters.current[i * 2 + 1] ??= new OneEuro())
          return [fx.filter(q.x, t), fy.filter(q.y, t), q.visibility ?? 0]
        })
      }
      const f = { t, p }
      frames.current.push(f)
      if (frames.current.length > 3600) frames.current.splice(0, 600)
      setLatest(f)
      count++
      inferSum += ms
      if (now - lastStat > 500) {
        setStat({ fps: (count * 1000) / (now - lastStat), inferMs: inferSum / count, w: video.videoWidth, h: video.videoHeight })
        count = 0
        inferSum = 0
        lastStat = now
      }
    }
    t0 = performance.now()
    raf = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(raf)
  }, [video, opts.enabled, opts.clock, opts.smooth])

  return { frames, latest, w: stat.w, h: stat.h, fps: stat.fps, inferMs: stat.inferMs, ready, delegate, error, version, reset }
}
