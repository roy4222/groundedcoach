import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Landmark, PoseFrame } from '../types'
import type { PoseDetector } from './landmarker'
import { createCameraSource, createVideoSource } from './videoPose'

/** 假的 video：測試呼叫 show(t) 就像瀏覽器顯示了一個新畫面（走 requestVideoFrameCallback）。 */
class FakeVideo extends EventTarget {
  readyState = 4
  videoWidth = 640
  videoHeight = 480
  currentTime = 0
  muted = false
  playsInline = false
  loop = false
  src = ''
  srcObject: unknown = null
  play = vi.fn(async () => {})
  pause = vi.fn()
  private pending: VideoFrameRequestCallback | null = null
  requestVideoFrameCallback(cb: VideoFrameRequestCallback) {
    this.pending = cb
    return 1
  }
  cancelVideoFrameCallback() {
    this.pending = null
  }
  show(mediaTime: number) {
    this.currentTime = mediaTime
    const cb = this.pending
    this.pending = null
    cb?.(0, { mediaTime } as VideoFrameCallbackMetadata)
  }
}
const asVideo = (v: FakeVideo) => v as unknown as HTMLVideoElement

/** 假推論：33 點都一樣，值由 `at(影片時間)` 決定。 */
function fakeDetector(at: (t: number) => [number, number]): PoseDetector {
  return {
    model: 'full',
    delegate: 'GPU',
    detect: (video) => {
      const [x, y] = at(video.currentTime)
      return Array.from({ length: 33 }, (): Landmark => [x, y, 0.9])
    },
    close: vi.fn(),
  }
}

afterEach(() => vi.unstubAllGlobals())

describe('createVideoSource', () => {
  it('影片時間倒回去（循環）：先 onReset，再從頭推；平滑重來，不被上一輪拉住', async () => {
    const video = new FakeVideo()
    const src = createVideoSource({ video: asVideo(video), loadDetector: async () => fakeDetector((t) => [0.2 + t, 0.5]) })
    const log: (string | PoseFrame)[] = []
    await src.start((f) => log.push(f), { onReset: () => log.push('reset') })
    for (const t of [0, 0.1, 0.2, 0.3, 0.3, 0, 0.1]) video.show(t)

    const ts = log.map((e) => (typeof e === 'string' ? e : e.t))
    expect(ts).toEqual([0, 0.1, 0.2, 0.3, 'reset', 0, 0.1]) // 同一個畫面（0.3 兩次）只推一次
    const afterReset = log[5] as PoseFrame
    expect(afterReset.p?.[0][0]).toBe(0.2) // 平滑從頭開始：第一幀等於原始值
    expect(src.size()).toEqual({ w: 640, h: 480 })
    expect(src.stats().delegate).toBe('GPU')
  })

  it('影片檔：模型載好、先在第一個畫面暖機（第一次推論要幾百毫秒）才開始播，開頭的畫面不會在載模型時就播過去', async () => {
    // ROY-764：以前一開始就播，模型載完、第一次推論又卡 0.4–0.6 秒，第一個有人的畫面常常已經舉到一半，第 1 下就沒數到
    const video = new FakeVideo()
    const log: string[] = []
    video.play = vi.fn(async () => void log.push('play'))
    let loaded: (d: PoseDetector) => void = () => {}
    const detector = fakeDetector(() => [0.5, 0.5])
    const detect = detector.detect
    detector.detect = (v, ms) => (log.push(`detect@${v.currentTime}`), detect(v, ms))
    const src = createVideoSource({ video: asVideo(video), src: '/clip.mp4', loadDetector: () => new Promise((r) => (loaded = r)) })
    const frames: PoseFrame[] = []
    const started = src.start((f) => frames.push(f))
    await new Promise((r) => setTimeout(r, 0))
    expect(log).toEqual([]) // 模型還沒好：不播
    loaded(detector)
    await started
    expect(log).toEqual(['detect@0', 'play']) // 先暖機（結果不推出去）再播
    expect(frames).toEqual([])
    video.show(0.04)
    expect(frames.map((f) => f.t)).toEqual([0.04])
  })

  it('One Euro 開關：同一段雜訊輸入，開的時候抖動比較小；關的時候原樣輸出', async () => {
    // 站著不動（0.5, 0.5）＋固定種子的雜訊，30 fps 跑 3 秒
    let seed = 7
    const rand = () => ((seed = (seed * 16807) % 2147483647) / 2147483647 - 0.5) * 0.02
    const noise = Array.from({ length: 90 }, () => [rand(), rand()] as const)
    const raw = (t: number): [number, number] => {
      const [nx, ny] = noise[Math.round(t * 30)]
      return [0.5 + nx, 0.5 + ny]
    }
    const run = async (smoothing: boolean) => {
      const video = new FakeVideo()
      const src = createVideoSource({ video: asVideo(video), smoothing, loadDetector: async () => fakeDetector(raw) })
      const frames: PoseFrame[] = []
      await src.start((f) => frames.push(f))
      for (let i = 0; i < 90; i++) video.show(i / 30)
      src.stop()
      return frames
    }
    /** 抖動：相鄰兩幀 x、y 位移的平均絕對值（33 點平均） */
    const jitter = (frames: PoseFrame[]) => {
      let sum = 0
      let n = 0
      for (let i = 1; i < frames.length; i++)
        frames[i].p?.forEach(([x, y], k) => {
          const [px, py] = frames[i - 1].p?.[k] ?? [x, y]
          sum += Math.abs(x - px) + Math.abs(y - py)
          n += 2
        })
      return sum / n
    }

    const on = await run(true)
    const off = await run(false)
    expect(off.map((f) => f.p?.[0].slice(0, 2))).toEqual(noise.map((_, i) => raw(i / 30)))
    expect(jitter(on)).toBeLessThan(jitter(off) * 0.6)
  })
})

describe('createCameraSource', () => {
  it('建立時不要權限、不載模型；start 才開鏡頭並掛到 video；stop 關掉鏡頭與模型', async () => {
    const track = { stop: vi.fn() }
    const stream = { getTracks: () => [track] }
    const getUserMedia = vi.fn(async () => stream)
    vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } })
    const detector = fakeDetector(() => [0.5, 0.5])
    const loadDetector = vi.fn(async () => detector)
    const video = new FakeVideo()

    const src = createCameraSource({ video: asVideo(video), model: 'lite', loadDetector })
    expect(getUserMedia).not.toHaveBeenCalled()
    expect(loadDetector).not.toHaveBeenCalled()

    const frames: PoseFrame[] = []
    await src.start((f) => frames.push(f))
    expect(loadDetector).toHaveBeenCalledWith('lite')
    expect(getUserMedia).toHaveBeenCalledWith(expect.objectContaining({ audio: false }))
    expect(video.srcObject).toBe(stream)
    expect(src.stream).toBe(stream)
    video.show(0)
    expect(frames).toHaveLength(1)

    src.stop()
    expect(track.stop).toHaveBeenCalled()
    expect(detector.close).toHaveBeenCalled()
    expect(src.stream).toBeNull()
    video.show(1)
    expect(frames).toHaveLength(1)
  })

  it('start 還在等時被 stop 再 start（React StrictMode）：晚到的舊鏡頭關掉，新的不受影響', async () => {
    const pending: ((s: unknown) => void)[] = []
    vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: () => new Promise((r) => pending.push(r)) } })
    const video = new FakeVideo()
    const src = createCameraSource({ video: asVideo(video), loadDetector: async () => fakeDetector(() => [0.5, 0.5]) })
    const old = { stop: vi.fn() }
    const cur = { stop: vi.fn() }
    const oldStream = { getTracks: () => [old] }
    const curStream = { getTracks: () => [cur] }

    const first = src.start(() => {})
    src.stop()
    const second = src.start(() => {})
    pending[1](curStream)
    await second
    pending[0](oldStream)
    await first

    expect(old.stop).toHaveBeenCalled()
    expect(cur.stop).not.toHaveBeenCalled()
    expect(video.srcObject).toBe(curStream)
    expect(src.stream).toBe(curStream)
  })
})
