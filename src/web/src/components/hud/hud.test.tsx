import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { CheckList } from './blocks'
import { curveCache, curveGeometry, revealCard, type CurvePoint } from './geometry'
import { RepStrip } from './RepStrip'

// vitest 跑在 Node、沒有 DOM：用伺服器渲染看畫面上的字。
// useStrings 讀語言要 useSyncExternalStore，伺服器渲染沒有 getServerSnapshot 會丟錯，所以只把「讀語言」換成固定中文。
vi.mock('@/lib/i18n', async (importOriginal) => {
  const i18n = await importOriginal<typeof import('@/lib/i18n')>()
  return { ...i18n, useStrings: (s: Parameters<typeof i18n.pick>[0]) => i18n.pick(s, 'zh') }
})

const win = { t0: 0, t1: 10, yMin: 0, yMax: 180 }
const points: CurvePoint[] = [
  { t: 1, v: 90 },
  { t: 2, v: 120 },
  { t: 3, v: null },
  { t: 4, v: 60 },
]

describe('角度曲線：路徑只在資料或視窗變時重算', () => {
  it('同一個 points 陣列、同樣的視窗和高度 → 回同一份幾何（不重算）', () => {
    const geometry = curveCache()
    const first = geometry(points, win, 130)
    expect(geometry(points, { ...win }, 130)).toBe(first)
  })

  it('換資料（新陣列）、移動視窗、改高度 → 重算', () => {
    const geometry = curveCache()
    const first = geometry(points, win, 130)
    const moreData = geometry([...points, { t: 5, v: 100 }], win, 130)
    expect(moreData).not.toBe(first)
    expect(moreData.line).not.toBe(first.line)
    expect(geometry(points, { ...win, t0: 2 }, 130)).not.toBe(geometry(points, win, 130))
    expect(geometry(points, win, 200)).not.toBe(geometry(points, win, 130))
  })

  it('看不到（null）的地方斷線，視窗外的點不畫', () => {
    const { line } = curveGeometry(points, { ...win, t1: 3.5 }, 130)
    expect(line.match(/M/g)).toHaveLength(1) // t=4 在視窗外：只剩斷線前那一段
    expect(curveGeometry(points, win, 130).line.match(/M/g)).toHaveLength(2)
  })
})

describe('每下小卡列：自動捲到目前那一下', () => {
  const strip = (scrollLeft: number) => ({ scrollLeft, clientWidth: 440, scrollTo: vi.fn() })

  it('目前那一下在列的右邊看不到 → 捲到列的中間', () => {
    const s = strip(0)
    revealCard(s, { offsetLeft: 8 * 132, offsetWidth: 124 })
    expect(s.scrollTo).toHaveBeenCalledExactlyOnceWith({ left: 8 * 132 - (440 - 124) / 2, behavior: 'smooth' })
  })

  it('捲過頭（在左邊看不到）也會捲回來；最左邊不捲成負的', () => {
    const s = strip(600)
    revealCard(s, { offsetLeft: 0, offsetWidth: 124 })
    expect(s.scrollTo).toHaveBeenCalledExactlyOnceWith({ left: 0, behavior: 'smooth' })
  })

  it('已經整張看得到、或找不到那張卡 → 不動', () => {
    const s = strip(100)
    revealCard(s, { offsetLeft: 200, offsetWidth: 124 })
    revealCard(s, null)
    expect(s.scrollTo).not.toHaveBeenCalled()
  })

  it('目前那一下有標記（框起來）；其他張沒有', () => {
    const html = renderToStaticMarkup(<RepStrip reps={[1, 2, 3].map((n) => ({ n, value: 100, segs: ['ok'] }))} current={2} />)
    expect(html.match(/aria-current="true"/g)).toHaveLength(1)
    expect(html).toMatch(/data-rep="2" aria-current="true"/)
    expect(html).toContain('第 2 下')
  })
})

describe('檢查清單', () => {
  it('等待狀態顯示「等待」，不顯示數值', () => {
    const html = renderToStaticMarkup(<CheckList items={[{ key: 'body', label: '身體不晃', value: '12°', status: 'wait' }]} />)
    expect(html).toContain('等待')
    expect(html).not.toContain('12°')
  })

  it('看不到又沒有值 → 「看不到」；要改照樣顯示量到的值', () => {
    const html = renderToStaticMarkup(
      <CheckList items={[{ key: 'arm', label: '上臂不晃', status: 'unknown' }, { key: 'slow', label: '慢慢放', value: '0.5 s', status: 'fix' }]} />,
    )
    expect(html).toContain('看不到')
    expect(html).toContain('0.5 s')
    expect(html).not.toContain('等待')
  })
})
