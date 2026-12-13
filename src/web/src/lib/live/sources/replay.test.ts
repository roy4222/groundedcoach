import { readFileSync } from 'node:fs'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PoseFrame } from '../types'
import { createReplaySource, type PoseFixture } from './replay'

const fixture: PoseFixture = JSON.parse(
  readFileSync(new URL('../fixtures/bicep_curl_side_kimmerle.json', import.meta.url), 'utf8'),
)

// 重播不該碰 MediaPipe：只要有人 import 套件就記下來。
const mediapipe = vi.hoisted(() => ({ imported: false }))
vi.mock('@mediapipe/tasks-vision', () => {
  mediapipe.imported = true
  return {}
})

const FIXTURE_URL = '/dev/bicep_curl_side_kimmerle.json'

beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] }))
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('createReplaySource', () => {
  it('照夾具的時間推出一模一樣的幀；只下載夾具，沒有 .task 或 wasm 請求', async () => {
    const fetchSpy = vi.fn(async (input: RequestInfo | URL) =>
      String(input) === FIXTURE_URL ? new Response(JSON.stringify(fixture)) : new Response('not found', { status: 404 }),
    )
    vi.stubGlobal('fetch', fetchSpy)
    const src = createReplaySource({ fixture: FIXTURE_URL })
    expect(fetchSpy).not.toHaveBeenCalled() // 建立時不載

    const got: PoseFrame[] = []
    const onEnd = vi.fn()
    await src.start((f) => got.push(f), { onEnd })
    expect(src.size()).toEqual({ w: 1280, h: 720 })

    await vi.advanceTimersByTimeAsync(10_000)
    expect(got.length).toBe(fixture.frames.filter((f) => f.t <= 10).length)
    expect(src.stats().fps).toBeCloseTo(fixture.fps ?? 0, 0)
    expect(src.stats().msPerFrame).toBeNull()

    await vi.runAllTimersAsync()
    expect(got).toEqual(fixture.frames)
    expect(onEnd).toHaveBeenCalledOnce()

    const urls = fetchSpy.mock.calls.map(([u]) => String(u))
    expect(urls).toEqual([FIXTURE_URL])
    expect(urls.filter((u) => /\.task|\.wasm|wasm/.test(u))).toEqual([])
    expect(mediapipe.imported).toBe(false)
  })

  it('循環：播完一輪先 onReset，再從第一幀重來；stop 之後不再推', async () => {
    const short: PoseFixture = { w: 4, h: 3, fps: 10, frames: [0, 0.1, 0.2].map((t) => ({ t, p: null })) }
    const log: string[] = []
    const src = createReplaySource({ fixture: short, loop: true })
    await src.start((f) => log.push(String(f.t)), { onReset: () => log.push('reset'), onEnd: () => log.push('end') })
    await vi.advanceTimersByTimeAsync(550)
    src.stop()
    await vi.advanceTimersByTimeAsync(1000)
    expect(log).toEqual(['0', '0.1', '0.2', 'reset', '0', '0.1', '0.2'])
  })
})
