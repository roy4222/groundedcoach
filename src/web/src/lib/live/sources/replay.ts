/**
 * 重播骨架點：照夾具裡每幀的 `t` 把幀推出去（不用鏡頭、不載 MediaPipe），給即時頁開發、展示與測試用。
 * 夾具格式見 `../fixtures/README.md`：`{ w, h, fps, frames: PoseFrame[] }`。
 * - `fixture` 可以直接給物件，或給網址（start 時才下載）。
 * - `speed` 倍速（預設 1）；`loop` 播完隔一幀的時間先 onReset 再從頭（預設不循環，播完 onEnd）。
 */
import type { PoseFrame } from '../types'
import { RateMeter, type PoseSource } from './source'

export type PoseFixture = { w: number; h: number; fps?: number; frames: PoseFrame[] }

export type ReplaySourceOptions = { fixture: PoseFixture | string; loop?: boolean; speed?: number }

/** 檢查夾具的外形（不逐點檢查）；不對就丟錯。 */
export function parsePoseFixture(json: unknown): PoseFixture {
  const f = json as Partial<PoseFixture> | null
  const ok =
    typeof f?.w === 'number' &&
    typeof f.h === 'number' &&
    Array.isArray(f.frames) &&
    f.frames.every((fr) => typeof fr?.t === 'number' && (fr.p === null || Array.isArray(fr.p)))
  if (!ok) throw new Error('pose fixture: need { w, h, frames: { t, p }[] }')
  return f as PoseFixture
}

export function createReplaySource(opts: ReplaySourceOptions): PoseSource {
  const speed = opts.speed ?? 1
  const meter = new RateMeter()
  let fixture: PoseFixture | null = typeof opts.fixture === 'string' ? null : parsePoseFixture(opts.fixture)
  let timer: ReturnType<typeof setTimeout> | undefined
  let run = 0

  const stop = () => {
    run++
    clearTimeout(timer)
    meter.reset()
  }

  return {
    async start(onFrame, events = {}) {
      stop()
      const my = run
      if (!fixture) {
        const res = await fetch(opts.fixture as string)
        if (!res.ok) throw new Error(`pose fixture: HTTP ${res.status}`)
        fixture = parsePoseFixture(await res.json())
      }
      if (my !== run) return
      const { frames } = fixture
      const gap = 1 / (fixture.fps ?? 10)
      let i = 0
      let lap = 0
      let origin = performance.now()
      const next = () => {
        if (i >= frames.length) {
          if (!opts.loop || frames.length === 0) return events.onEnd?.()
          i = 0
          lap++
          origin += ((frames[frames.length - 1].t - frames[0].t + gap) * 1000) / speed
        }
        const due = origin + ((frames[i].t - frames[0].t) * 1000) / speed
        timer = setTimeout(() => {
          if (my !== run) return
          if (i === 0 && lap > 0) {
            meter.reset()
            events.onReset?.()
            if (my !== run) return
          }
          meter.tick()
          onFrame(frames[i++])
          if (my === run) next()
        }, Math.max(0, due - performance.now()))
      }
      next()
    },
    stop,
    stats: () => meter.read(),
    size: () => (fixture ? { w: fixture.w, h: fixture.h } : null),
  }
}
