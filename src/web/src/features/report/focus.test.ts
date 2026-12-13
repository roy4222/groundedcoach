import { describe, expect, it } from 'vitest'
import { cropBox } from './frames'
import { keyframeFor } from './keyframes'

const kf = (rep: number, role: 'bottom' | 'mid' | 'top') => ({
  id: `rep${rep}_${role}`,
  rep,
  role,
  frame_idx: 0,
  t_sec: rep + (role === 'bottom' ? 0 : role === 'mid' ? 0.3 : 0.6),
  ref: `kf/rep${rep}_${role}.jpg`,
  w: 480,
  h: 640,
  sha256: '0'.repeat(64),
})
const KEYFRAMES = [1, 2].flatMap((r) => (['bottom', 'mid', 'top'] as const).map((role) => kf(r, role)))

describe('總結頁的關鍵幀（ROY-782）', () => {
  it('配圖：那一列檢查的關鍵幀裡挑規則指定的那一刻；沒有那一刻退中段；列沒給關鍵幀時用那一下的', () => {
    expect(keyframeFor(KEYFRAMES, { rep: 2, keyframes: ['rep2_bottom', 'rep2_mid', 'rep2_top'] }, 'top')?.id).toBe('rep2_top')
    expect(keyframeFor(KEYFRAMES, { rep: 2, keyframes: ['rep2_bottom', 'rep2_mid'] }, 'top')?.id).toBe('rep2_mid')
    expect(keyframeFor(KEYFRAMES, { rep: 1, keyframes: [] }, 'bottom')?.id).toBe('rep1_bottom')
    // 列上的關鍵幀 session 裡沒有（例：session 和報告下數對不上）：用那一下的；那一下也沒有就是 null
    expect(keyframeFor(KEYFRAMES, { rep: 1, keyframes: ['rep9_top'] }, 'top')?.id).toBe('rep1_top')
    expect(keyframeFor(KEYFRAMES, { rep: 8, keyframes: ['rep8_top'] }, 'top')).toBeNull()
  })

  it('裁成正方形：框住看得到的骨架點、四周留白、不超出圖；點太少時框整張圖', () => {
    const box = cropBox([{ x: 200, y: 100 }, null, { x: 280, y: 500 }], 480, 640)
    expect(box.w).toBe(box.h)
    expect(box.w).toBeCloseTo(400 * 1.28)
    expect(box.x).toBeCloseTo((480 - 512) / 2) // 正方形比圖還寬：左右置中，兩邊補黑
    expect(box.y).toBeGreaterThanOrEqual(0)
    expect(box.y + box.h).toBeLessThanOrEqual(640)
    // 點在框裡
    for (const p of [{ x: 200, y: 100 }, { x: 280, y: 500 }]) {
      expect(p.x).toBeGreaterThanOrEqual(box.x)
      expect(p.x).toBeLessThanOrEqual(box.x + box.w)
      expect(p.y).toBeGreaterThanOrEqual(box.y)
      expect(p.y).toBeLessThanOrEqual(box.y + box.h)
    }
    expect(cropBox([{ x: 1, y: 1 }], 480, 640)).toEqual({ x: -80, y: 0, w: 640, h: 640 })
    // 人很小：至少框短邊的三成
    expect(cropBox([{ x: 900, y: 500 }, { x: 910, y: 520 }], 1920, 1080).w).toBeCloseTo(324)
  })
})
