import { describe, expect, it } from 'vitest'
import { KEYPOINT_NAMES } from '@contracts/common'
import { userKeypoints } from '@/lib/overlay/align'
import ghostFixture from '../fixtures/ghost_keypoints.json'
import { TimelineSchema } from '../protocol'
import { coverRect, STALE_MS, viewOf } from './ghost'

describe('coverRect：object-cover 顯示時整張影像在畫布上的範圍', () => {
  it('直式畫布放 4:3 影像：等比放大到填滿高度，左右裁掉一樣多', () => {
    const r = coverRect(390, 520, 640, 480)
    expect(r.h).toBeCloseTo(520)
    expect(r.w).toBeCloseTo(640 * (520 / 480))
    expect(r.x).toBeCloseTo((390 - r.w) / 2)
    expect(r.y).toBeCloseTo(0)
  })

  it('還不知道影片大小（0×0）：當成整個畫布', () => {
    expect(coverRect(390, 520, 0, 0)).toEqual({ x: 0, y: 0, w: 390, h: 520 })
  })
})

const timeline = TimelineSchema.parse(ghostFixture)
const kpEvents = timeline.events.filter((e) => e.event.type === 'keypoints')

describe('viewOf：即時沒有後端視角，用肩寬判斷正面／側面', () => {
  const rect = { x: 0, y: 0, w: 480, h: 640 }
  const first = kpEvents[0]!.event as Extract<(typeof kpEvents)[number]['event'], { type: 'keypoints' }>

  it('範例的正面站姿 → front', () => {
    expect(viewOf(userKeypoints(first.points, KEYPOINT_NAMES, rect))).toBe('front')
  })

  it('兩肩疊在一起（側身）→ side；一邊肩膀看不到也是 side', () => {
    const side = first.points.map((p, i) => (i === 5 || i === 6 ? ([p[0], 0.5, p[2]] as typeof p) : p))
    expect(viewOf(userKeypoints(side, KEYPOINT_NAMES, rect))).toBe('side')
    const hidden = first.points.map((p, i) => (i === 6 ? ([p[0], p[1], 0.1] as typeof p) : p))
    expect(viewOf(userKeypoints(hidden, KEYPOINT_NAMES, rect))).toBe('side')
  })
})

describe('疊圖用的範例時間軸（fixtures/ghost_keypoints.json）', () => {
  it('keypoints 夠密（每秒約 10 則），中間有一段超過 STALE_MS 沒有 keypoints', () => {
    const at = kpEvents.map((e) => e.at_ms)
    const gaps = at.slice(1).map((t, i) => t - at[i]!)
    expect(gaps.filter((g) => g <= 100).length).toBe(gaps.length - 1)
    expect(Math.max(...gaps)).toBeGreaterThan(STALE_MS)
  })
})
