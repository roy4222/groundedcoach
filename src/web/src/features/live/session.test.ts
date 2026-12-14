import { readFileSync } from 'node:fs'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PoseFixture } from '@/lib/live/sources/replay'
import type { PoseSource } from '@/lib/live/sources/source'
import type { PoseFrame } from '@/lib/live/types'
import type { Segment } from './recorder'
import { analyze } from '@/lib/live/engine'
import { judgeSet, LiveSession, TICK_MS, type SetEndReason } from './session'

const fixture: PoseFixture = JSON.parse(readFileSync(new URL('../../lib/live/fixtures/bicep_curl_side_kimmerle.json', import.meta.url), 'utf8'))

/** 側面彎舉的前 3 下（第 3 下在 11.09 秒放到底），之後停在放到底的姿勢 restSec 秒。 */
function threeReps(restSec: number): PoseFrame[] {
  const head = fixture.frames.filter((f) => f.t <= 11.1)
  const last = head.at(-1)!
  const tail = Array.from({ length: Math.round(restSec * 12) }, (_, i) => ({ t: last.t + (i + 1) / 12, p: last.p }))
  return [...head, ...tail]
}

describe('judgeSet：這組什麼時候結束', () => {
  const at = (now: number, more: Partial<Parameters<typeof judgeSet>[0]> = {}) => judgeSet({ reps: 1, lastEnd: 10, lastAway: null, now, segStart: 0, ...more })

  it('還沒數到 1 下：不結束、不倒數', () => {
    expect(judgeSet({ reps: 0, lastEnd: null, lastAway: 5, now: 30, segStart: 0 })).toEqual({ end: null, countdown: null })
  })
  it('結算後 1 秒才出現倒數 3、2、1，4 秒結束', () => {
    expect(at(10.9)).toEqual({ end: null, countdown: null })
    expect(at(11.1).countdown).toBe(3)
    expect(at(12.5).countdown).toBe(2)
    expect(at(13.9).countdown).toBe(1)
    expect(at(14)).toEqual({ end: 'idle', countdown: null })
  })
  it('活動量離開「放開」就重新計算', () => {
    expect(at(14, { lastAway: 12 })).toEqual({ end: null, countdown: 2 })
    expect(at(16, { lastAway: 12 }).end).toBe('idle')
  })
  it('一段 55 秒：有 1 下以上結束這組，沒有就丟掉重錄', () => {
    expect(at(55, { lastAway: 54.9 }).end).toBe('cap')
    expect(judgeSet({ reps: 0, lastEnd: null, lastAway: null, now: 55, segStart: 0 }).end).toBe('discard')
    expect(judgeSet({ reps: 0, lastEnd: null, lastAway: null, now: 54.9, segStart: 0 }).end).toBe(null)
  })
  it('倒數秒數可以縮短（測試、展示用）', () => {
    expect(judgeSet({ reps: 1, lastEnd: 0, lastAway: null, now: 2, segStart: 0 }, 2).end).toBe('idle')
  })
})

/** 手動推幀的來源：測試直接控制每一幀。 */
function manualSource() {
  let push: ((f: PoseFrame) => void) | null = null
  let reset: (() => void) | undefined
  let end: (() => void) | undefined
  const source: PoseSource = {
    start: async (onFrame, events) => {
      push = onFrame
      reset = events?.onReset
      end = events?.onEnd
    },
    stop: vi.fn(() => {
      push = null
    }),
    stats: () => ({ fps: 0, msPerFrame: null }),
    size: () => ({ w: fixture.w, h: fixture.h }),
  }
  return { source, feed: (frames: PoseFrame[]) => frames.forEach((f) => push?.(f)), reset: () => reset?.(), end: () => end?.() }
}

function setup(opts: { recording?: boolean; rule?: 'idle' | 'lap'; record?: false } = {}) {
  const src = manualSource()
  const segments: (Segment & { finish: ReturnType<typeof vi.fn>; discard: ReturnType<typeof vi.fn> })[] = []
  const sets: { reason: SetEndReason; reps: number; clip: Promise<Blob> | null }[] = []
  const session = new LiveSession({
    exercise: 'bicep_curl',
    source: src.source,
    rule: opts.rule ?? 'idle',
    // record: false＝不錄的來源（範例影片，LivePage 給 null）
    record:
      opts.record === false
        ? null
        : () => {
            const id = segments.length
            const seg = { finish: vi.fn(async () => new Blob([`seg${id}`])), discard: vi.fn() }
            segments.push(seg)
            return seg
          },
    onSet: (s) => sets.push(s),
  })
  session.setRecording(opts.recording ?? true)
  return { ...src, session, segments, sets, tick: () => vi.advanceTimersByTime(TICK_MS) }
}

beforeEach(() => vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] }))
afterEach(() => vi.useRealTimers())

describe('LiveSession', () => {
  it('3 下後停 5 秒：自動結束一次，交出這段影片，次數歸零並開新的一段', async () => {
    const s = setup()
    await s.session.start()
    expect(s.segments).toHaveLength(1)
    s.feed(threeReps(3))
    s.tick()
    expect(s.session.getSnapshot().analysis?.reps).toHaveLength(3)
    expect(s.session.getSnapshot().countdown).toBe(1)
    expect(s.sets).toEqual([])

    s.feed(threeReps(5).slice(-24))
    s.tick()
    expect(s.sets.map(({ reason, reps }) => ({ reason, reps }))).toEqual([{ reason: 'idle', reps: 3 }])
    expect(await (await s.sets[0].clip)?.text()).toBe('seg0')
    expect(s.segments[0].discard).not.toHaveBeenCalled()
    expect(s.segments).toHaveLength(2)
    expect(s.session.getSnapshot()).toMatchObject({ analysis: null, recording: true })
    s.tick()
    expect(s.sets).toHaveLength(1)
  })

  it('沒同意：照樣分組，但不錄、clip 是 null', async () => {
    const s = setup({ recording: false })
    await s.session.start()
    s.feed(threeReps(5))
    s.tick()
    expect(s.sets).toEqual([{ reason: 'idle', reps: 3, clip: null }])
    expect(s.segments).toHaveLength(0)
  })

  it('換動作（dispose）時錄到一半的片段丟掉：不交出、不再分組，來源停掉', async () => {
    const s = setup()
    await s.session.start()
    s.feed(threeReps(0.6).slice(0, -1))
    s.tick()
    expect(s.session.getSnapshot().analysis?.reps.length).toBeGreaterThan(0)
    s.session.dispose()
    expect(s.segments[0].discard).toHaveBeenCalledOnce()
    expect(s.segments[0].finish).not.toHaveBeenCalled()
    expect(s.source.stop).toHaveBeenCalled()
    s.feed(threeReps(6))
    s.tick()
    expect(s.sets).toEqual([])
  })

  it('「結束這組」至少要 1 下', async () => {
    const s = setup()
    await s.session.start()
    s.feed(fixture.frames.slice(0, 10))
    s.tick()
    s.session.endSet('manual')
    expect(s.sets).toEqual([])
    s.feed(threeReps(0.6).slice(10))
    s.tick()
    s.session.endSet('manual')
    expect(s.sets.map((x) => x.reason)).toEqual(['manual'])
  })

  it('「結束並看總結」（stop）有數到：最後算一次、交出這段影片，畫面停在這組的次數，之後不再分組', async () => {
    const s = setup()
    await s.session.start()
    s.feed(threeReps(0.6))
    s.tick()
    expect(s.session.stop()).toBe(3)
    expect(s.sets.map(({ reason, reps }) => ({ reason, reps }))).toEqual([{ reason: 'manual', reps: 3 }])
    expect(await (await s.sets[0].clip)?.text()).toBe('seg0')
    expect(s.source.stop).toHaveBeenCalled()
    expect(s.session.getSnapshot()).toMatchObject({ recording: false })
    expect(s.session.getSnapshot().analysis?.reps).toHaveLength(3)
    s.feed(threeReps(6))
    s.tick()
    expect(s.session.stop()).toBe(0)
    expect(s.sets).toHaveLength(1)
  })

  it('「結束並看總結」0 下：直接停，丟掉錄到一半的、不交出', async () => {
    const s = setup()
    await s.session.start()
    s.feed(fixture.frames.slice(0, 10))
    s.tick()
    expect(s.session.stop()).toBe(0)
    expect(s.sets).toEqual([])
    expect(s.segments[0].discard).toHaveBeenCalledOnce()
    expect(s.segments[0].finish).not.toHaveBeenCalled()
    expect(s.source.stop).toHaveBeenCalled()
  })

  it('範例影片（lap）播到一半按「結束並看總結」：交出到目前為止的次數，之後播完也不再交', async () => {
    const s = setup({ rule: 'lap', recording: false, record: false })
    await s.session.start()
    s.feed(threeReps(0.6))
    expect(s.session.stop()).toBe(3)
    s.end()
    expect(s.sets).toEqual([{ reason: 'manual', reps: 3, clip: null }])
  })

  it('暫停（Start 之前、倒數中也是）：暫停時的幀不算進這組，錄影也暫停', async () => {
    const s = setup()
    s.session.pause()
    await s.session.start()
    s.feed(threeReps(0.6))
    s.tick()
    expect(s.session.getSnapshot().analysis).toBeNull()
    expect(s.session.getFrame(), '骨架照樣畫').not.toBeNull()
    s.session.resume()
    s.feed(threeReps(2).map((f) => ({ ...f, t: f.t + 20 })))
    s.tick()
    expect(s.session.getSnapshot().analysis?.reps).toHaveLength(3)
  })

  it('暫停的那段時間不算：繼續後接著暫停前的時間（不會一繼續就被 55 秒上限結束）', async () => {
    const s = setup()
    await s.session.start()
    const frames = threeReps(5)
    s.feed(frames.filter((f) => f.t <= 12))
    s.tick()
    expect(s.session.getSnapshot().analysis?.reps).toHaveLength(3)
    s.session.pause()
    s.feed(frames.filter((f) => f.t > 12 && f.t <= 13).map((f) => ({ ...f, t: f.t + 50 })))
    s.tick()
    expect(s.sets).toEqual([])
    s.session.resume()
    s.feed(frames.filter((f) => f.t > 13).map((f) => ({ ...f, t: f.t + 50 })))
    s.tick()
    // 沒扣掉暫停的 50 秒的話，這段已經 63 秒，會被 55 秒上限（cap）結束
    expect(s.sets.map(({ reason, reps }) => ({ reason, reps }))).toEqual([{ reason: 'idle', reps: 3 }])
  })

  /**
   * ROY-796：這組的計時（clockFrom）。第一組照舊從 Start 之後的第一幀算；一組自動結束後，鏡頭照樣有幀進來，
   * 以前下一組的計時馬上從 00:00 又開始跑（休息的時間也算進下一組）。改成等開始動（離開「放開」的那一幀）才起算。
   */
  it('計時：第一組從第一幀起算；自動結束後的下一組休息時不起算，開始動才從離開「放開」那一幀算', async () => {
    const s = setup({ recording: false })
    await s.session.start()
    const first = threeReps(5)
    s.feed(first.slice(0, 30))
    s.tick()
    expect(s.session.getSnapshot().clockFrom).toBe(first[0].t)
    s.feed(first.slice(30))
    s.tick()
    expect(s.sets).toHaveLength(1)
    // 下一組：停在放開的姿勢 3 秒，不起算（畫面顯示 00:00）
    const last = first.at(-1)!
    const still = Array.from({ length: 36 }, (_, i) => ({ t: last.t + (i + 1) / 12, p: last.p }))
    s.feed(still)
    s.tick()
    expect(s.session.getSnapshot().analysis).not.toBeNull()
    expect(s.session.getSnapshot().clockFrom).toBeNull()
    // 開始做下一組的第 1 下：從離開「放開」的那一幀起算（比站著的那 3 秒晚）
    const t0 = still.at(-1)!.t
    s.feed(fixture.frames.filter((f) => f.t <= 3.9).map((f) => ({ ...f, t: f.t + t0 + 1 / 12 })))
    s.tick()
    const from = s.session.getSnapshot().clockFrom
    expect(from).not.toBeNull()
    expect(from!).toBeGreaterThan(t0)
    expect(from!).toBeLessThan(s.session.getSnapshot().now)
  })

  it('每一幀都看有沒有剛結算的一下：不用等 0.15 秒的重算，結算的那一幀就出現在畫面上（ROY-781 驗收 1）', async () => {
    const s = setup()
    await s.session.start()
    const frames = threeReps(3)
    const seen: { reps: number; t: number }[] = []
    s.session.subscribe(() => {
      const n = s.session.getSnapshot().analysis?.reps.length ?? 0
      if (n > (seen.at(-1)?.reps ?? 0)) seen.push({ reps: n, t: s.session.getSnapshot().now })
    })
    // 一幀一幀推、每幀之間過 33 ms（鏡頭每秒 30 幀的節奏），0.15 秒一次的重算照樣跑：兩次重算之間會來 4–5 幀
    for (const f of frames) {
      s.feed([f])
      vi.advanceTimersByTime(33)
    }
    expect(seen.map((x) => x.reps)).toEqual([1, 2, 3])
    // 每一下出現的那一幀，正好是規則引擎第一次算得出這一下的那一幀
    for (const { reps, t } of seen) {
      const upTo = frames.filter((f) => f.t <= t)
      expect(analyze('bicep_curl', upTo, fixture.w, fixture.h).reps).toHaveLength(reps)
      expect(analyze('bicep_curl', upTo.slice(0, -1), fixture.w, fixture.h).reps).toHaveLength(reps - 1)
    }
  })

  it('55 秒沒有數到 1 下：丟掉重錄，不送', async () => {
    const s = setup()
    await s.session.start()
    const still = fixture.frames[0]
    s.feed(Array.from({ length: 56 * 12 }, (_, i) => ({ t: i / 12, p: still.p })))
    s.tick()
    expect(s.sets).toEqual([])
    expect(s.segments[0].discard).toHaveBeenCalledOnce()
    expect(s.segments).toHaveLength(2)
  })

  it('範例影片（lap）：沒有 4 秒規則；倒回開頭後才說播完，也記得上一輪的次數', async () => {
    const s = setup({ rule: 'lap', recording: false })
    await s.session.start()
    s.feed(threeReps(6))
    s.tick()
    expect(s.sets).toEqual([])
    s.reset()
    s.session.endSet('lap')
    expect(s.sets).toEqual([{ reason: 'lap', reps: 3, clip: null }])
  })

  it('範例影片播完（onEnd）：交出這一組，畫面停在這組的次數，不歸零重數', async () => {
    const s = setup({ rule: 'lap', recording: false })
    await s.session.start()
    s.feed(threeReps(6))
    s.end()
    expect(s.sets).toEqual([{ reason: 'lap', reps: 3, clip: null }])
    s.tick()
    expect(s.session.getSnapshot().analysis?.reps).toHaveLength(3)
  })

  it('範例影片播完時最後一下剛放到底（還在等結算）：照樣算進這組，交出 10 下、畫面也停在 10 下', async () => {
    const s = setup({ rule: 'lap', recording: false, record: false })
    await s.session.start()
    // 片尾卡（找不到人）提早到 34.5 秒：第 10 下 34.12 秒放到底，還不到平常結算的 0.5 秒
    s.feed(fixture.frames.map((f) => (f.t > 34.5 ? { t: f.t, p: null } : f)))
    s.tick()
    expect(s.session.getSnapshot().analysis?.reps).toHaveLength(9) // 還在播：不提早結算
    s.end()
    expect(s.sets).toEqual([{ reason: 'lap', reps: 10, clip: null }])
    expect(s.session.getSnapshot().analysis?.reps).toHaveLength(10)
  })

  it('範例影片（不錄）播到一半才按同意：不重來，已經數到的骨架和次數都留著（第 1 下不被切掉）', async () => {
    const s = setup({ rule: 'lap', recording: false, record: false })
    await s.session.start()
    const frames = threeReps(1)
    s.feed(frames.filter((f) => f.t <= 1.4)) // PM 腳本：按「範例」1.5 秒後按同意，片子在第 1 下舉到一半
    s.session.setRecording(true)
    s.feed(frames.filter((f) => f.t > 1.4))
    s.end()
    expect(s.sets).toEqual([{ reason: 'lap', reps: 3, clip: null }])
  })
})
