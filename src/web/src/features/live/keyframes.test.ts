import { describe, expect, it } from 'vitest'
import { fitSize, nearest } from './keyframes'

describe('關鍵幀尺寸：長邊 640、每邊 256–1568（後端上限）', () => {
  it('橫的、直的鏡頭：長邊縮到 640', () => {
    expect(fitSize(1280, 720)).toEqual({ w: 640, h: 360 })
    expect(fitSize(720, 1280)).toEqual({ w: 360, h: 640 })
  })
  it('小畫面也放到長邊 640；長邊 640 時短邊不到 256 就放到短邊 256', () => {
    expect(fitSize(320, 240)).toEqual({ w: 640, h: 480 })
    expect(fitSize(1600, 400)).toEqual({ w: 1024, h: 256 })
  })
  it('太扁（短邊放到 256 長邊就超過 1568）、沒有尺寸：不留', () => {
    expect(fitSize(3000, 400)).toBeNull()
    expect(fitSize(0, 720)).toBeNull()
  })
})

describe('挑最接近的候選幀', () => {
  const items = [{ t: 1 }, { t: 1.25 }, { t: 1.5 }, { t: 2 }]
  it('取最近的；一樣近取前面的', () => {
    expect(nearest(items, 1.3)).toEqual({ t: 1.25 })
    expect(nearest(items, 1.75)).toEqual({ t: 1.5 })
  })
  it('差太多（> 0.5 秒）就沒有', () => {
    expect(nearest(items, 2.75)).toBeNull()
    expect(nearest([], 1)).toBeNull()
  })
})
