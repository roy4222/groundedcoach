import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MARGIN_MS, type RecorderLike, startRecording, TAIL_MS, type Take } from './recorder'

/** 假的 MediaRecorder：start 後每次 tick 吐一段資料；stop 時吐最後一段再發 onstop。 */
class FakeRecorder {
  state: RecordingState = 'inactive'
  mimeType = 'video/webm'
  ondataavailable: ((event: BlobEvent) => void) | null = null
  onstop: ((event: Event) => void) | null = null
  start = vi.fn(() => {
    this.state = 'recording'
  })
  stop = vi.fn(() => {
    this.state = 'inactive'
    this.emitChunk('tail')
    this.onstop?.(new Event('stop'))
  })
  emitChunk(text: string) {
    this.ondataavailable?.({ data: new Blob([text]) } as BlobEvent)
  }
}

let rec: FakeRecorder
beforeEach(() => {
  vi.useFakeTimers({ now: 1_000_000 })
  rec = new FakeRecorder()
})
afterEach(() => vi.useRealTimers())

function record(maxMs: number) {
  const onSetEnd = vi.fn()
  const takes: Take[] = []
  const recording = startRecording(rec as unknown as RecorderLike, {
    maxMs,
    mimeType: 'video/webm',
    onSetEnd,
    onDone: (t) => takes.push(t),
  })
  return { recording, onSetEnd, takes }
}

describe('startRecording', () => {
  it('到上限自動停：上限減尾巴、再減餘裕時發一組結束，再多錄尾巴，總長短於上限', async () => {
    const { onSetEnd, takes } = record(2000)
    expect(rec.start).toHaveBeenCalledOnce()
    rec.emitChunk('a')

    vi.advanceTimersByTime(2000 - TAIL_MS - MARGIN_MS - 1)
    expect(onSetEnd).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(onSetEnd).toHaveBeenCalledOnce()
    expect(rec.stop).not.toHaveBeenCalled() // 還在錄尾巴

    vi.advanceTimersByTime(TAIL_MS)
    expect(rec.stop).toHaveBeenCalledOnce()
    expect(takes).toHaveLength(1)
    expect(takes[0]!.durationMs).toBe(2000 - MARGIN_MS)
    expect(takes[0]!.durationMs).toBeLessThan(2000)
    expect(takes[0]!.mimeType).toBe('video/webm')
    expect(await takes[0]!.blob.text()).toBe('atail')
  })

  it('計時器每次都晚到（手機忙、切到背景）：錄滿的一組仍短於上限', () => {
    const LATE_MS = 200
    const onSetEnd = vi.fn()
    const takes: Take[] = []
    startRecording(rec as unknown as RecorderLike, {
      maxMs: 60_000,
      mimeType: 'video/webm',
      onSetEnd,
      onDone: (t) => takes.push(t),
      clock: {
        now: () => Date.now(),
        setTimeout: (fn, ms) => setTimeout(fn, ms + LATE_MS),
        clearTimeout: (id) => clearTimeout(id as ReturnType<typeof setTimeout>),
      },
    })
    vi.advanceTimersByTime(70_000)
    expect(onSetEnd).toHaveBeenCalledOnce()
    expect(takes).toHaveLength(1)
    expect(takes[0]!.durationMs).toBeLessThan(60_000)
  })

  it('使用者按停：一組結束只發一次（連按、再撞上限都一樣）', () => {
    const { recording, onSetEnd, takes } = record(60_000)
    vi.advanceTimersByTime(3000)
    recording.stop()
    recording.stop()
    vi.advanceTimersByTime(60_000)
    recording.stop()
    expect(onSetEnd).toHaveBeenCalledOnce()
    expect(rec.stop).toHaveBeenCalledOnce()
    expect(takes).toHaveLength(1)
    expect(takes[0]!.durationMs).toBe(3000 + TAIL_MS)
  })

  it('取消：不發一組結束、不交影片，計時器也清掉', () => {
    const { recording, onSetEnd, takes } = record(2000)
    vi.advanceTimersByTime(500)
    recording.cancel()
    vi.advanceTimersByTime(10_000)
    recording.stop()
    expect(onSetEnd).not.toHaveBeenCalled()
    expect(takes).toHaveLength(0)
    expect(rec.stop).toHaveBeenCalledOnce()
  })

  it('瀏覽器自己停（相機被搶走）：交出已錄的部分，不發一組結束，之後也不會自動停', () => {
    const { recording, onSetEnd, takes } = record(2000)
    rec.emitChunk('a')
    vi.advanceTimersByTime(500)
    rec.stop() // 不是我們叫停的
    expect(takes).toHaveLength(1)
    vi.advanceTimersByTime(10_000)
    recording.stop()
    expect(onSetEnd).not.toHaveBeenCalled()
    expect(rec.stop).toHaveBeenCalledOnce()
    expect(takes).toHaveLength(1)
  })

  it('瀏覽器沒回報格式時用呼叫端給的', () => {
    rec.mimeType = ''
    const { recording, takes } = record(5000)
    recording.stop()
    vi.advanceTimersByTime(TAIL_MS)
    expect(takes[0]!.mimeType).toBe('video/webm')
    expect(takes[0]!.blob.type).toBe('video/webm')
  })
})
