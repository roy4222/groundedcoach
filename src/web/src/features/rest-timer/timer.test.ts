import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import { emit } from '@/lib/events'
import { createRestTimer, FALLBACK_REST_SEC, listenLivePause, MAX_REST_SEC, restSecondsFor, startOnSetEnd, STEP_SEC } from './timer'

// 目錄範例檔（C1c）：秒數一律從這裡讀，測試不寫死秒數。
const catalogs = import.meta.glob<z.output<typeof Catalog>>('../../../../../contracts/fixtures/catalog/*.json', {
  eager: true,
  import: 'default',
})
const catalog = catalogs['../../../../../contracts/fixtures/catalog/exercises.json']!
const curlRest = catalog.exercises.find((e) => e.id === 'bicep_curl')!.rest_sec_by_level!

beforeEach(() => vi.useFakeTimers({ now: 1_000_000 }))
afterEach(() => vi.useRealTimers())

const flush = () => vi.advanceTimersByTimeAsync(0)

describe('收到 set_end 就開始倒數', () => {
  it('從目錄的建議秒數開始倒數，不用按任何按鈕', async () => {
    const timer = createRestTimer()
    const secondsFor = vi.fn(async (exercise: string) => restSecondsFor(catalog, exercise, 'beginner')!)
    const off = startOnSetEnd(timer, secondsFor)

    expect(timer.get().phase).toBe('idle')
    emit('set_end', { exercise: 'bicep_curl', reps: 0 })
    await flush()
    expect(secondsFor).toHaveBeenCalledExactlyOnceWith('bicep_curl')
    expect(timer.get()).toMatchObject({ phase: 'running', totalSec: curlRest.beginner })
    expect(timer.remaining()).toBe(curlRest.beginner)

    vi.advanceTimersByTime(10_000)
    expect(timer.remaining()).toBe(curlRest.beginner - 10)
    off()
  })

  it('查秒數花的時間也算在休息裡；查不到用預設秒數', async () => {
    const timer = createRestTimer()
    const off = startOnSetEnd(timer, () => new Promise((_, reject) => setTimeout(() => reject(new Error('down')), 2000)))
    emit('set_end', { exercise: 'bicep_curl', reps: 0 })
    await vi.advanceTimersByTimeAsync(2000)
    expect(timer.get()).toMatchObject({ phase: 'running', totalSec: FALLBACK_REST_SEC })
    expect(timer.remaining()).toBe(FALLBACK_REST_SEC - 2)
    off()
  })

  it('查秒數時被關掉、或有更新的一次開始：晚到的查詢作廢', async () => {
    const timer = createRestTimer()
    const slow = (sec: number) => () => new Promise<number>((r) => setTimeout(() => r(sec), 1000))
    const off = startOnSetEnd(timer, slow(60))
    emit('set_end', { exercise: 'bicep_curl', reps: 0 })
    timer.dismiss()
    await vi.advanceTimersByTimeAsync(1000)
    expect(timer.get().phase).toBe('idle')

    emit('set_end', { exercise: 'bicep_curl', reps: 0 })
    const manual = timer.startLater()
    await vi.advanceTimersByTimeAsync(500)
    manual(45)
    await vi.advanceTimersByTimeAsync(1000)
    expect(timer.get()).toMatchObject({ phase: 'running', totalSec: 45 })
    off()
  })

  it('取消訂閱後不再自動開始', async () => {
    const timer = createRestTimer()
    startOnSetEnd(timer, async () => 60)()
    emit('set_end', { exercise: 'bicep_curl', reps: 0 })
    await flush()
    expect(timer.get().phase).toBe('idle')
  })
})

describe('目錄的休息秒數', () => {
  it.each(Object.entries(catalogs))('%s：每個有秒數的動作，新手不少於中階、中階不少於老手', (_file, c) => {
    const withRest = c.exercises.filter((e) => e.rest_sec_by_level)
    expect(withRest.length).toBeGreaterThan(0)
    for (const e of withRest) {
      const beginner = restSecondsFor(c, e.id, 'beginner')!
      const intermediate = restSecondsFor(c, e.id, 'intermediate')!
      const advanced = restSecondsFor(c, e.id, 'advanced')!
      expect(beginner).toBeGreaterThanOrEqual(intermediate)
      expect(intermediate).toBeGreaterThanOrEqual(advanced)
    }
  })

  it('動作不在目錄、或還沒有秒數（即將推出）回 null', () => {
    expect(restSecondsFor(catalog, 'no_such_exercise', 'beginner')).toBeNull()
    const comingSoon = catalog.exercises.find((e) => e.rest_sec_by_level === null)!
    expect(restSecondsFor(catalog, comingSoon.id, 'advanced')).toBeNull()
  })
})

describe('加減 15 秒', () => {
  it('倒數中加減一次 15 秒', () => {
    const timer = createRestTimer()
    timer.start(60)
    timer.adjust(STEP_SEC)
    expect(timer.remaining()).toBe(75)
    timer.adjust(-STEP_SEC)
    timer.adjust(-STEP_SEC)
    expect(timer.remaining()).toBe(45)
    expect(STEP_SEC).toBe(15)
  })

  it('減到 0 算休息結束；結束後按加會再倒數 15 秒；不超過上限', () => {
    const onDone = vi.fn()
    const timer = createRestTimer({ onDone })
    timer.start(10)
    timer.adjust(-STEP_SEC)
    expect(timer.get().phase).toBe('done')
    expect(onDone).toHaveBeenCalledOnce()

    timer.adjust(-STEP_SEC) // 結束後按減：沒反應
    expect(timer.get().phase).toBe('done')
    timer.adjust(STEP_SEC)
    expect(timer.get().phase).toBe('running')
    expect(timer.remaining()).toBe(15)

    timer.start(MAX_REST_SEC)
    timer.adjust(STEP_SEC)
    expect(timer.remaining()).toBe(MAX_REST_SEC)
  })
})

/** ROY-796：即時頁按暫停時，休息倒數跟著停（Boss：「按了暫停，計時還在跑」），按繼續接著倒數。 */
describe('暫停、繼續', () => {
  it('暫停時剩幾秒不變、時間到也不結束；繼續後從暫停時剩的秒數接著倒', () => {
    const onDone = vi.fn()
    const timer = createRestTimer({ onDone })
    timer.start(30)
    vi.advanceTimersByTime(10_000)
    timer.pause()
    expect(timer.get()).toMatchObject({ phase: 'paused', totalSec: 30 })
    expect(timer.remaining()).toBe(20)
    vi.advanceTimersByTime(60_000)
    timer.sync()
    expect(timer.get().phase).toBe('paused')
    expect(timer.remaining()).toBe(20)
    expect(onDone).not.toHaveBeenCalled()
    timer.resume()
    expect(timer.get().phase).toBe('running')
    expect(timer.remaining()).toBe(20)
    vi.advanceTimersByTime(20_000)
    expect(timer.get().phase).toBe('done')
    expect(onDone).toHaveBeenCalledOnce()
  })

  it('沒在倒數時暫停、繼續沒反應；暫停中加減秒數、關掉都照樣可以', () => {
    const timer = createRestTimer()
    timer.pause()
    expect(timer.get().phase).toBe('idle')
    timer.resume()
    expect(timer.get().phase).toBe('idle')
    timer.start(60)
    timer.pause()
    timer.adjust(STEP_SEC)
    expect(timer.get().phase).toBe('paused')
    expect(timer.remaining()).toBe(75)
    timer.dismiss()
    expect(timer.get().phase).toBe('idle')
  })

  it('即時頁發 live_pause：暫停／繼續休息倒數（listenLivePause）', () => {
    const timer = createRestTimer()
    const off = listenLivePause(timer)
    timer.start(40)
    emit('live_pause', { paused: true })
    expect(timer.get().phase).toBe('paused')
    vi.advanceTimersByTime(5000)
    emit('live_pause', { paused: false })
    expect(timer.get().phase).toBe('running')
    expect(timer.remaining()).toBe(40)
    off()
    emit('live_pause', { paused: true })
    expect(timer.get().phase).toBe('running')
  })
})

describe('歸零提示', () => {
  it('時間到轉成結束，提示只響一次；關掉回到閒置', () => {
    const onDone = vi.fn()
    const timer = createRestTimer({ onDone })
    const listener = vi.fn()
    timer.subscribe(listener)
    timer.start(30)
    vi.advanceTimersByTime(29_999)
    expect(timer.get().phase).toBe('running')
    expect(timer.remaining()).toBe(1)
    vi.advanceTimersByTime(1)
    expect(timer.get().phase).toBe('done')
    expect(timer.remaining()).toBe(0)
    vi.advanceTimersByTime(60_000)
    timer.sync()
    expect(onDone).toHaveBeenCalledOnce()
    timer.dismiss()
    expect(timer.get().phase).toBe('idle')
    expect(listener).toHaveBeenCalledTimes(3) // running、done、idle
  })
})

describe('切到背景再回來', () => {
  it('剩餘秒數照時間差算，不是暫停（背景時計時器沒跑也一樣）', () => {
    const onDone = vi.fn()
    const timer = createRestTimer({ onDone })
    timer.start(90)
    vi.advanceTimersByTime(5000)
    // 背景：系統時間往前走 40 秒，但計時器一次都沒跑（手機鎖屏時 JS 被暫停）
    vi.setSystemTime(Date.now() + 40_000)
    expect(timer.remaining()).toBe(45)
    expect(timer.get().phase).toBe('running')

    // 背景待得比剩下的還久：回前景一同步就是結束，提示響一次
    vi.setSystemTime(Date.now() + 120_000)
    expect(timer.remaining()).toBe(0)
    timer.sync()
    expect(timer.get().phase).toBe('done')
    expect(onDone).toHaveBeenCalledOnce()
  })
})
