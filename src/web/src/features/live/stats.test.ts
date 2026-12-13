import { describe, expect, it } from 'vitest'
import { pick } from '@/lib/i18n'
import { isLowFps, LOW_FPS, statsText } from './stats'
import strings from './strings'

const snap = (fps: number, state: 'starting' | 'live' | 'error' = 'live') => ({ state, stats: { fps, msPerFrame: 20, delegate: 'GPU' as const } })

describe('幀率提示：fps < 15 時即時次數僅供參考', () => {
  it('低於 15 才算低；15 剛好不算', () => {
    expect(LOW_FPS).toBe(15)
    expect(isLowFps(snap(14.9))).toBe(true)
    expect(isLowFps(snap(8))).toBe(true)
    expect(isLowFps(snap(15))).toBe(false)
    expect(isLowFps(snap(30))).toBe(false)
  })

  it('骨架模型還在載入（fps 0、starting）或開不起來時不提示', () => {
    expect(isLowFps(snap(0))).toBe(false)
    expect(isLowFps(snap(5, 'starting'))).toBe(false)
    expect(isLowFps(snap(5, 'error'))).toBe(false)
  })

  it('提示字：中文「幀率太低，即時次數僅供參考」；英文沒有中文字', () => {
    expect(pick(strings, 'zh').lowFps).toBe('幀率太低，即時次數僅供參考')
    expect(pick(strings, 'en').lowFps).not.toMatch(/[一-鿿]/)
  })

  it('效能一行：載入中、或「GPU · 12 fps · 每幀 20 ms」', () => {
    const t = pick(strings, 'zh')
    expect(statsText(t, snap(12, 'starting'))).toBe(t.statsLoading)
    expect(statsText(t, snap(12))).toBe('GPU · 12 fps · 每幀 20 ms')
  })
})
