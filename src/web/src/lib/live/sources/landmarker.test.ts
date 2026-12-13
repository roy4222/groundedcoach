import { afterEach, describe, expect, it, vi } from 'vitest'
import { blockUsageMetrics, loadPoseDetector } from './landmarker'

const mp = vi.hoisted(() => ({
  imported: false,
  delegates: [] as string[],
  options: [] as unknown[],
}))
vi.mock('@mediapipe/tasks-vision', () => {
  mp.imported = true
  return {
    FilesetResolver: { forVisionTasks: async (base: string) => ({ base }) },
    PoseLandmarker: {
      createFromOptions: async (_fileset: unknown, options: { baseOptions: { delegate: string } }) => {
        mp.delegates.push(options.baseOptions.delegate)
        mp.options.push(options)
        if (options.baseOptions.delegate === 'GPU') throw new Error('no WebGL2')
        return {
          detectForVideo: () => ({ landmarks: [[{ x: 0.1, y: 0.2, z: 0, visibility: 0.9 }]] }),
          close: vi.fn(),
        }
      },
    },
  }
})

afterEach(() => vi.unstubAllGlobals())

describe('loadPoseDetector', () => {
  it('用到才載入；先試 GPU，建不起來退 CPU；模型從 /pose/models 下載', async () => {
    expect(mp.imported).toBe(false) // import 這個檔不會載 MediaPipe
    const fetchSpy = vi.fn(async (_input: RequestInfo | URL) => new Response(new Uint8Array([1, 2, 3]), { headers: { 'content-type': 'application/octet-stream' } }))
    vi.stubGlobal('fetch', fetchSpy)

    const detector = await loadPoseDetector('full')
    expect(mp.imported).toBe(true)
    expect(fetchSpy.mock.calls.map(([u]) => String(u))).toEqual(['/pose/models/pose_landmarker_full.task'])
    expect(mp.delegates).toEqual(['GPU', 'CPU'])
    expect(mp.options[1]).toMatchObject({ runningMode: 'VIDEO', numPoses: 1 })
    expect(detector.delegate).toBe('CPU')
    expect(detector.detect({} as HTMLVideoElement, 1)).toEqual([[0.1, 0.2, 0.9]])
  })

  it('模型不在（dev server 回 SPA 的 index.html）時講清楚要先跑 pose-assets', async () => {
    vi.stubGlobal('fetch', async () => new Response('<!doctype html>', { headers: { 'content-type': 'text/html' } }))
    await expect(loadPoseDetector('heavy')).rejects.toThrow(/pose-assets/)
  })
})

describe('blockUsageMetrics', () => {
  it('送到 odml.pa.googleapis.com（MediaPipe 使用統計）的 fetch 直接失敗、不出網路；其他照舊；只包一次', async () => {
    const inner = vi.fn(async () => new Response('ok'))
    const host = { fetch: inner as unknown as typeof fetch }
    blockUsageMetrics(host)
    const guarded = host.fetch
    blockUsageMetrics(host)
    expect(host.fetch).toBe(guarded)

    await expect(host.fetch('https://odml.pa.googleapis.com/v1/log', { method: 'POST' })).rejects.toThrow(TypeError)
    await expect(host.fetch(new Request('https://odml.pa.googleapis.com/v1/log'))).rejects.toThrow(TypeError)
    await expect(host.fetch(new URL('https://odml.pa.googleapis.com/v1/log'))).rejects.toThrow(TypeError)
    expect(await (await host.fetch('/pose/models/pose_landmarker_full.task')).text()).toBe('ok')
    expect(inner).toHaveBeenCalledOnce()
  })
})
