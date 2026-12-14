import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { analyze } from '@/lib/live/engine'
import { EXERCISES } from '@/lib/live/exercises'
import { KEYFRAME_ROLES, keyframeTimes } from '@/lib/live/repJudge'
import type { PhaseKey, PoseFrame } from '@/lib/live/types'
import { fitSize, FrameRing, nearest } from './keyframes'

describe('關鍵幀尺寸：長邊 640、每邊 256–1568（後端上限）', () => {
  it('橫的、直的鏡頭：長邊縮到 640', () => {
    expect(fitSize(1280, 720)).toEqual({ w: 640, h: 360 })
    expect(fitSize(720, 1280)).toEqual({ w: 360, h: 640 })
  })
  it('小畫面也放到長邊 640；長邊 640 時短邊不到 256 就放到短邊 256', () => {
    expect(fitSize(320, 240)).toEqual({ w: 640, h: 480 })
    expect(fitSize(1600, 400)).toEqual({ w: 1024, h: 256 })
  })
  it('太扁（短邊放到 256 長邊就超過 1568）、沒有尺寸：不留', () => {
    expect(fitSize(3000, 400)).toBeNull()
    expect(fitSize(0, 720)).toBeNull()
  })
})

describe('挑最接近的候選幀', () => {
  const items = [{ t: 1 }, { t: 1.25 }, { t: 1.5 }, { t: 2 }]
  it('取最近的；一樣近取前面的', () => {
    expect(nearest(items, 1.3)).toEqual({ t: 1.25 })
    expect(nearest(items, 1.75)).toEqual({ t: 1.5 })
  })
  it('差太多（> 0.5 秒）就沒有', () => {
    expect(nearest(items, 2.75)).toBeNull()
    expect(nearest([], 1)).toBeNull()
  })
})

/**
 * 候選幀的記憶體（ROY-793，#127 審查 P2-2）：每張 640x360 RGBA 約 0.92 MB，以前一直留 6 秒（約 60 張、55 MB），
 * 還回來的 canvas 也全部留著重複用。手機（iOS Safari）壓力大，這裡鎖住上限張數。
 * vitest 跑在 node、沒有 DOM：用假的 canvas，記下建過幾張、現在還佔著像素（寬高不是 0）的有幾張。
 */
describe('候選幀的上限（1280x720；沒寫幀率的是鏡頭每秒 30 幀）', () => {
  const SIZE = { w: 1280, h: 720 }
  const draw = () => {}
  function fakeCanvases() {
    const made: { width: number; height: number }[] = []
    vi.stubGlobal('document', {
      createElement: () => {
        const c = { width: 0, height: 0, getContext: () => ({}) }
        made.push(c)
        return c
      },
    })
    return { made, live: () => made.filter((c) => c.width > 0 && c.height > 0).length }
  }
  afterEach(() => vi.unstubAllGlobals())

  it('一下一直沒結算（20 秒都在做）：候選幀最多 30 張，佔著像素的 canvas 最多 34 張', () => {
    const { live } = fakeCanvases()
    const ring = new FrameRing()
    for (let i = 0; i <= 20 * 30; i++) {
      ring.push(i / 30, SIZE, draw, false)
      expect(ring.size).toBeLessThanOrEqual(30)
      expect(live()).toBeLessThanOrEqual(34)
    }
  })

  it('沒有一下在做（在起點、看不到人）：只留最近 1.5 秒，最多 13 張', () => {
    const { live } = fakeCanvases()
    const ring = new FrameRing()
    for (let i = 0; i <= 20 * 30; i++) ring.push(i / 30, SIZE, draw, true)
    expect(ring.size).toBeLessThanOrEqual(13)
    expect(live()).toBeLessThanOrEqual(13 + 4)
  })

  it('做 10 下（每下前面站 2 秒、舉 2 秒、放 4 秒）：每下都挑得到三張（差不到 0.15 秒），佔著像素的 canvas 一直不超過 34 張', () => {
    const { live } = fakeCanvases()
    const ring = new FrameRing()
    let [t0, most] = [0, 0]
    for (let k = 0; k < 10; k++) {
      // 站 2 秒 → start → 舉 2 秒 → top → 放 4 秒 → end → 再 0.6 秒結算
      const [start, top, end] = [t0 + 2, t0 + 4, t0 + 8]
      const settle = end + 0.6
      for (let t = t0; t <= settle; t += 1 / 30) {
        ring.push(t, SIZE, draw, t < start)
        most = Math.max(most, live())
      }
      const times = keyframeTimes('bicep_curl', { start, top, end })
      const picked = ring.take(times)
      for (const role of ['bottom', 'mid', 'top'] as const) {
        expect(picked.has(role), `第 ${k + 1} 下 ${role}`).toBe(true)
        expect(Math.abs(picked.times[role]! - times[role]), `第 ${k + 1} 下 ${role}`).toBeLessThanOrEqual(0.15)
      }
      picked.release()
      t0 = settle
    }
    expect(most).toBeLessThanOrEqual(34)
  })

  /**
   * 幀率低的時候（ROY-794，#129 審查 P2-1）：以前「相鄰兩張差不到 0.3 秒才拿掉」在每秒 12、13 幀時一張都拿不掉
   * （兩張候選幀差 0.167、0.154 秒），硬上限 30 張先砍最舊的，只往回約 5 秒，慢的一下（舉 2 秒、放 4 秒）沒有 mid。
   * 掃各種幀率 × 快慢：每下都要挑得到三張、候選幀一直不超過 30 張。
   * 挑到的差多少：每 0.3 秒一格留一張，最多差（0.3＋兩張候選幀的間隔）的一半；每秒 8 幀以上間隔不到 0.2 秒，所以不超過 0.25 秒。
   */
  const FPS = [8, 10, 12, 13, 15, 24, 30, 60]
  const TEMPO = [
    { up: 0.5, down: 1 },
    { up: 1, down: 2 },
    { up: 2, down: 4 },
  ]
  const CASES = FPS.flatMap((fps) => TEMPO.map((tempo) => ({ fps, ...tempo })))
  it.each(CASES)('每秒 $fps 幀、舉 $up 秒放 $down 秒：每下都挑得到 bottom、mid、top（差不到 0.25 秒），候選幀最多 30 張', ({ fps, up, down }) => {
    fakeCanvases()
    const ring = new FrameRing()
    let [i, t0] = [0, 0]
    for (let k = 0; k < 3; k++) {
      // 站 2 秒 → start → 舉 → top → 放 → end → 再 0.6 秒結算
      const start = t0 + 2
      const [top, end] = [start + up, start + up + down]
      const settle = end + 0.6
      for (let t = i / fps; t <= settle; t = ++i / fps) {
        ring.push(t, SIZE, draw, t < start)
        expect(ring.size).toBeLessThanOrEqual(30)
      }
      const times = keyframeTimes('bicep_curl', { start, top, end })
      const picked = ring.take(times)
      expect(Object.keys(picked.times).sort(), `第 ${k + 1} 下`).toEqual(['bottom', 'mid', 'top'])
      for (const role of KEYFRAME_ROLES) expect(Math.abs(picked.times[role]! - times[role]), `第 ${k + 1} 下 ${role}`).toBeLessThanOrEqual(0.25)
      picked.release()
      t0 = settle
    }
  })

  /**
   * 真的規則引擎＋Kimmerle 側面彎舉前 3 下（每秒 12 幀），照 session 的做法：階段每 0.3 秒（2 倍速重播的 0.15 秒）更新一次，
   * 每結算一下就挑。一下放回起點後要再等約 0.5 秒才結算：只看「在起點」就少留的話，這一下的到位、出力段那幾張會被丟掉。
   */
  it('Kimmerle 3 下：每一下 bottom、mid、top 都挑得到；做完停在起點時只留 1.5 秒', () => {
    fakeCanvases()
    const K = JSON.parse(readFileSync(join(import.meta.dirname, '../../lib/live/fixtures/bicep_curl_side_kimmerle.json'), 'utf8')) as { w: number; h: number; frames: PoseFrame[] }
    const body = K.frames.filter((f) => f.t <= 11.1).map((f) => ({ ...f, t: f.t + 1.5 }))
    const still = (p: PoseFrame['p'], from: number, sec: number) => Array.from({ length: sec * 12 }, (_, i) => ({ t: from + i / 12, p }))
    const frames = [...still(body[0].p, 0, 1.5), ...body, ...still(body.at(-1)!.p, body.at(-1)!.t + 1 / 12, 6)]
    const ring = new FrameRing()
    const seen: PoseFrame[] = []
    let [phase, tick, n] = [null as PhaseKey | null, -Infinity, 0]
    for (const f of frames) {
      seen.push(f)
      ring.push(f.t, K, draw, phase === null || phase === EXERCISES.bicep_curl.phases[3])
      const a = analyze('bicep_curl', seen, K.w, K.h)
      if (f.t - tick >= 0.3) [phase, tick] = [a.phase, f.t]
      if (a.reps.length > n) {
        const picked = ring.take(keyframeTimes('bicep_curl', a.reps[n++]))
        expect(Object.keys(picked.times).sort(), `第 ${n} 下`).toEqual(['bottom', 'mid', 'top'])
        picked.release()
      }
    }
    expect(n).toBe(3)
    expect(ring.size).toBeLessThanOrEqual(13)
  })
})
