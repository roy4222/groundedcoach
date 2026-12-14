import { afterEach, describe, expect, it, vi } from 'vitest'
import { LiveAudio } from './audio'

/**
 * ROY-796 第 1 個 PR 第 2 輪審查留下的（第 2 個 PR 一起修）：
 * - 停掉舊句時直接 stop() 會「喀」一聲：每段語音接自己的 GainNode，停的時候 10–20 ms 內把音量降到 0，再在那之後 stop。
 * - 建議句念到一半在齒輪選單關掉語音：那句要馬上停（淡出），不能念完。
 * vitest 跑在 node、沒有 Web Audio：用假的 AudioContext 記下每個節點被怎麼排程。
 */
type Call = [string, ...number[]]
class FakeParam {
  value = 1
  calls: Call[] = []
  setValueAtTime(v: number, t: number) {
    this.calls.push(['set', v, t])
    this.value = v
  }
  linearRampToValueAtTime(v: number, t: number) {
    this.calls.push(['ramp', v, t])
  }
  setTargetAtTime(v: number, t: number, c: number) {
    this.calls.push(['target', v, t, c])
  }
  cancelScheduledValues(t: number) {
    this.calls.push(['cancel', t])
  }
}
class FakeNode {
  connected: unknown[] = []
  connect(n: unknown) {
    this.connected.push(n)
    return n
  }
  disconnect() {
    this.connected = []
  }
}
class FakeGain extends FakeNode {
  gain = new FakeParam()
}
class FakeSource extends FakeNode {
  buffer: unknown = null
  loop = false
  started = false
  stops: (number | undefined)[] = []
  onended: (() => void) | null = null
  start() {
    this.started = true
  }
  stop(when?: number) {
    this.stops.push(when)
  }
}
class FakeContext {
  static last: FakeContext
  currentTime = 10
  state = 'running'
  destination = new FakeNode()
  gains: FakeGain[] = []
  sources: FakeSource[] = []
  onstatechange: (() => void) | null = null
  constructor() {
    FakeContext.last = this
  }
  createGain() {
    const g = new FakeGain()
    this.gains.push(g)
    return g
  }
  createBufferSource() {
    const s = new FakeSource()
    this.sources.push(s)
    return s
  }
  decodeAudioData() {
    return Promise.resolve({ duration: 3 })
  }
  resume() {
    return Promise.resolve()
  }
  close() {
    return Promise.resolve()
  }
}

async function ready() {
  vi.stubGlobal('AudioContext', FakeContext)
  vi.stubGlobal('fetch', async () => new Response(new Uint8Array(8), { status: 200, headers: { 'content-type': 'audio/mpeg' } }))
  const audio = new LiveAudio()
  audio.preload(['/audio/cue/zh/bicep_curl.slow_lower.mp3', '/audio/cue/zh/bicep_curl.body_still.mp3'])
  audio.attach()
  for (let i = 0; i < 20; i++) await new Promise((ok) => setTimeout(ok, 0))
  const ctx = FakeContext.last
  /** 語音那段（不是背景音樂）的 source 和它自己的 GainNode */
  const voice = (i: number) => {
    const src = ctx.sources.filter((s) => !s.loop)[i]
    return { src, gain: src.connected[0] as FakeGain }
  }
  return { audio, ctx, voice }
}

describe('語音停掉時淡出、關語音就停（ROY-796 審查）', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('每段語音接自己的 GainNode（再接到總音量），不是直接接總音量', async () => {
    const { audio, ctx, voice } = await ready()
    expect(audio.cue('bicep_curl', 'slow_lower', 'zh')).toBe(true)
    const master = ctx.gains[0]
    const { gain } = voice(0)
    expect(gain).toBeInstanceOf(FakeGain)
    expect(gain, '不是總音量').not.toBe(master)
    expect(gain.connected).toEqual([master])
  })

  it('新的一句蓋過舊句：舊句 20 ms 內音量降到 0，stop 排在降完之後（不直接 stop，不會喀一聲）', async () => {
    const { audio, ctx, voice } = await ready()
    audio.cue('bicep_curl', 'slow_lower', 'zh')
    ctx.currentTime = 11
    audio.cue('bicep_curl', 'body_still', 'zh')
    const old = voice(0)
    const ramp = old.gain.gain.calls.find((c) => c[0] === 'ramp')
    expect(ramp, `舊句的音量排程：${JSON.stringify(old.gain.gain.calls)}`).toBeDefined()
    expect(ramp![1]).toBe(0)
    expect(ramp![2]).toBeGreaterThan(11)
    expect(ramp![2]).toBeLessThanOrEqual(11.02)
    expect(old.src.stops).toHaveLength(1)
    expect(old.src.stops[0], 'stop 排在淡出之後').toBeGreaterThanOrEqual(ramp![2])
    expect(old.src.stops[0]).toBeLessThanOrEqual(11.03)
    expect(audio.log.filter((e) => e.what === 'voice-stop').map((e) => e.name)).toEqual(['cue:zh/bicep_curl.slow_lower'])
  })

  it('建議句念到一半在齒輪選單關掉語音：那句馬上淡出停掉（記一筆 voice-stop）', async () => {
    const { audio, ctx, voice } = await ready()
    audio.setPrefs({ voice: true, music: true })
    audio.cue('bicep_curl', 'slow_lower', 'zh')
    ctx.currentTime = 12
    audio.setPrefs({ voice: false, music: true })
    const { src, gain } = voice(0)
    expect(gain.gain.calls.some((c) => c[0] === 'ramp' && c[1] === 0)).toBe(true)
    expect(src.stops).toHaveLength(1)
    expect(audio.log.at(-1)).toMatchObject({ what: 'voice-stop', name: 'cue:zh/bicep_curl.slow_lower' })
  })
})
