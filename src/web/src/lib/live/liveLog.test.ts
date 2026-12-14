import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { getCurrentLiveLog, isLivePageOpen, lastLiveLog, liveLogJobId, setCurrentLiveLog, setLivePageOpen, subscribeLiveLog } from './liveLog'

const KEY = '0b6f7b4e-1f6a-4c1e-9d2a-5d3e2b1a0c9f'
let store: Map<string, string>

beforeEach(() => {
  store = new Map()
  vi.stubGlobal('localStorage', { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) })
})
afterEach(() => {
  setCurrentLiveLog(null)
  vi.unstubAllGlobals()
})

describe('即時這組的 AI 流程紀錄（導覽列入口用，ROY-796）', () => {
  it('這組拿過 200 才有；換組、離開即時頁回 null；同一組重複給不通知', () => {
    const fn = vi.fn()
    const off = subscribeLiveLog(fn)
    expect(getCurrentLiveLog()).toBeNull()
    setCurrentLiveLog({ key: KEY, exercise: 'bicep_curl' }, 1000)
    expect(getCurrentLiveLog()).toEqual({ key: KEY, exercise: 'bicep_curl', at: 1000 })
    expect(liveLogJobId(getCurrentLiveLog()!)).toBe(`web-${KEY}`)
    setCurrentLiveLog({ key: KEY, exercise: 'bicep_curl' }, 2000)
    expect(fn).toHaveBeenCalledTimes(1)
    setCurrentLiveLog(null)
    expect(getCurrentLiveLog()).toBeNull()
    expect(fn).toHaveBeenCalledTimes(2)
    off()
  })

  it('即時頁開著（導覽列入口用新分頁開，審查 P2-3）：掛上 true、離開 false，有變才通知', () => {
    const fn = vi.fn()
    const off = subscribeLiveLog(fn)
    expect(isLivePageOpen()).toBe(false)
    setLivePageOpen(true)
    setLivePageOpen(true)
    expect(isLivePageOpen()).toBe(true)
    setLivePageOpen(false)
    expect(isLivePageOpen()).toBe(false)
    expect(fn).toHaveBeenCalledTimes(2)
    off()
  })

  it('最近一組記在這個瀏覽器：離開即時頁（current 變 null）之後入口頁照樣列得出來；格式不對當沒有', () => {
    expect(lastLiveLog()).toBeNull()
    setCurrentLiveLog({ key: KEY, exercise: 'goblet_squat' }, 5000)
    setCurrentLiveLog(null)
    expect(lastLiveLog()).toEqual({ key: KEY, exercise: 'goblet_squat', at: 5000 })
    store.set('gc.live.lastLogSet', JSON.stringify({ key: '../etc', exercise: 'x', at: 1 }))
    expect(lastLiveLog()).toBeNull()
    store.set('gc.live.lastLogSet', '{not json')
    expect(lastLiveLog()).toBeNull()
  })
})
