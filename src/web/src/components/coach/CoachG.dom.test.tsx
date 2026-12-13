// @vitest-environment happy-dom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CoachG, type CoachGProps } from './CoachG'

/**
 * CoachG 的外部行為（reviewer 第 1 輪 P1-1、P1-2）：真的把元件掛進 DOM，手動推 requestAnimationFrame，
 * 看 SVG 上的 data-mood 和各部位的 transform。motion.ts 的算式另在 motion.test.ts。
 */
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let now = 0
let pending: FrameRequestCallback | null = null
let reduce = false
let host: HTMLDivElement
let root: Root

beforeEach(() => {
  now = 1000
  pending = null
  reduce = false
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
    pending = cb
    return 1
  })
  vi.stubGlobal('cancelAnimationFrame', () => {
    pending = null
  })
  vi.spyOn(performance, 'now').mockImplementation(() => now)
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: reduce && q.includes('reduce'), media: q, addEventListener() {}, removeEventListener() {} }))
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const render = (p: CoachGProps) => act(() => root.render(<CoachG {...p} />))
/** 推 ms 毫秒的畫面（60 fps）。 */
function frames(ms: number) {
  for (let t = 0; t < ms; t += 16.7) {
    now += 16.7
    const cb = pending
    pending = null
    cb?.(now)
  }
}
const svg = () => host.querySelector<SVGSVGElement>('svg[data-testid="coach-g"]')!
const mood = () => svg().getAttribute('data-mood')
/** body 的 transform 開頭是 translate(x y)：回 y（往上是負的）。 */
const bodyY = () => Number(/translate\(([-\d.e]+) ([-\d.e]+)\)/.exec(svg().querySelector('[data-g="body"]')!.getAttribute('transform') ?? '')?.[2] ?? NaN)
/** 第一隻眼睛的 scale(sx sy)：回 sx。 */
const eyeScale = () => Number(/scale\(([-\d.e]+)/.exec(svg().querySelector('[data-g="eye"]')!.getAttribute('transform') ?? '')?.[1] ?? NaN)

describe('CoachG 掛進 DOM 的行為', () => {
  it('reaction 換新的 id：mood 變 happy、身體往上跳', () => {
    render({ reaction: null })
    frames(100)
    expect(mood()).toBe('idle')
    render({ reaction: { kind: 'good', id: 1 } })
    frames(330)
    expect(mood()).toBe('happy')
    expect(bodyY()).toBeLessThan(-10)
  })

  it('父元件重畫、傳一個新物件但 id 沒變：不再跳一次（即時頁每幀重畫）', () => {
    render({ reaction: { kind: 'good', id: 7 } })
    frames(1500)
    expect(mood()).toBe('idle')
    render({ reaction: { kind: 'good', id: 7 } })
    frames(200)
    expect(mood(), 'same id should not jump again').toBe('idle')
    render({ reaction: { kind: 'good', id: 8 } })
    frames(200)
    expect(mood()).toBe('happy')
  })

  it('mood="sleepy"：data-mood 是 sleepy', () => {
    render({ mood: 'sleepy' })
    frames(100)
    expect(mood()).toBe('sleepy')
  })

  it('系統設定減少動態效果：身體的 y 一直是 0（不浮動，做對也不跳）', () => {
    reduce = true
    render({ reaction: null })
    const ys: number[] = []
    for (let i = 0; i < 30; i++) {
      frames(50)
      ys.push(bodyY())
    }
    render({ reaction: { kind: 'good', id: 1 } })
    for (let i = 0; i < 10; i++) {
      frames(50)
      ys.push(bodyY())
    }
    expect(mood()).toBe('happy')
    expect(new Set(ys)).toEqual(new Set([0]))
  })

  it('點一下：眼睛放大（嚇一跳）', () => {
    render({})
    frames(100)
    expect(eyeScale()).toBeCloseTo(1, 2)
    act(() => svg().dispatchEvent(new MouseEvent('click', { bubbles: true })))
    frames(17)
    expect(eyeScale()).toBeGreaterThan(1.2)
  })
})
