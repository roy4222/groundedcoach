import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { CheckList } from './blocks'
import { curveCache, curveGeometry, revealCard, type CurvePoint } from './geometry'
import { RepStrip } from './RepStrip'
import { BONES, drawStage, projectPoints, videoRect, visibleRect, type Ctx2D, type Keypoint, type SkeletonKind, type StageColors } from './skeleton'
import { Stage } from './Stage'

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

  // ROY-764 驗收第 4 項：手機 390 寬的列 350 px。卡寬照列寬分（一列剛好三張：卡 111、間距 8），捲動停在卡的左緣。
  const phone = (scrollLeft: number) => ({ scrollLeft, clientWidth: 350, scrollTo: vi.fn() })
  const starts = (pitch: number, n: number) => Array.from({ length: n }, (_, i) => i * pitch)

  it('手機三下：三張整張放得下 → 不捲（以前卡寬 124、三張 388 px，會捲 38 px 把第 1 下切掉）', () => {
    const s = phone(0)
    revealCard(s, { offsetLeft: 2 * 119, offsetWidth: 111 }, starts(119, 3))
    expect(s.scrollTo).not.toHaveBeenCalled()
  })

  it('有給每張卡的左緣：停在卡的左緣；一列三張時目前那一下在中間、左邊是整張的前一下', () => {
    const s = phone(0)
    revealCard(s, { offsetLeft: 5 * 119, offsetWidth: 111 }, starts(119, 10))
    expect(s.scrollTo).toHaveBeenCalledExactlyOnceWith({ left: 4 * 119, behavior: 'smooth' })
  })

  it('一列兩張（置中會停在半張上）：挑整張看得到、最靠中間的卡緣，一樣近就挑左邊（多露出做完的那下）', () => {
    const s = phone(0)
    revealCard(s, { offsetLeft: 2 * 179, offsetWidth: 171 }, starts(179, 4))
    expect(s.scrollTo).toHaveBeenCalledExactlyOnceWith({ left: 179, behavior: 'smooth' })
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

// ── 影片疊骨架舞台 ──
const COLORS: StageColors = { bone: '#bone', boneHi: '#hi', dot: '#000', marks: ['#m1', '#m2', '#m3'], font: 'x' }

/** 假的畫布 context：記下裁切矩形、每條線（顏色＋兩端）、每個圓點的圓心。 */
function fakeCtx() {
  const log = { rects: [] as number[][], clips: 0, lines: [] as { color: string; from: number[]; to: number[] }[], dots: [] as number[][] }
  let pen = [0, 0]
  const ctx: Ctx2D = {
    lineCap: 'butt', lineWidth: 1, strokeStyle: '', fillStyle: '', font: '', textAlign: 'start', textBaseline: 'alphabetic',
    save() {}, restore() {}, beginPath() {}, stroke() {}, fill() {}, fillText() {},
    rect: (x, y, w, h) => void log.rects.push([x, y, w, h]),
    clip: () => void log.clips++,
    moveTo: (x, y) => void (pen = [x, y]),
    lineTo: (x, y) => {
      log.lines.push({ color: String(ctx.strokeStyle), from: pen, to: [x, y] })
      pen = [x, y]
    },
    arc: (x, y) => void log.dots.push([x, y]),
  }
  return { ctx, log }
}

/** 全部可見、分散在畫面中間的一組點。 */
const allVisible = (n: number): Keypoint[] => Array.from({ length: n }, (_, i) => ({ x: 0.3 + (0.4 * i) / n, y: 0.2 + (0.6 * i) / n, vis: 1 }))
const BOX = { w: 400, h: 400 }
const HD = { w: 1280, h: 720 }

describe('舞台：骨架只畫在影片看得到的範圍', () => {
  it('裁切矩形＝影片實際看得到的範圍：contain 是上下有黑邊的影片矩形', () => {
    const { ctx, log } = fakeCtx()
    const { clip } = drawStage(ctx, { box: BOX, media: HD, fit: 'contain', mirror: false, points: allVisible(33), skeleton: 'mediapipe33', colors: COLORS })
    expect(clip).toEqual({ x: 0, y: 87.5, w: 400, h: 225 }) // 1280×720 縮成 400×225，上下各 87.5 黑邊
    expect(log.rects).toEqual([[0, 87.5, 400, 225]])
    expect(log.clips).toBe(1)
  })

  it('裁切矩形＝影片實際看得到的範圍：cover 是整個框（影片比框大，左右被裁掉）', () => {
    const video = videoRect(BOX, HD, 'cover')
    expect(video.w).toBeCloseTo(711.11, 2) // 放大成 711×400，左右各裁掉約 155.6
    expect(video.x).toBeCloseTo(-155.56, 2)
    expect(visibleRect(BOX, video)).toEqual({ x: 0, y: 0, w: 400, h: 400 })
    const { ctx, log } = fakeCtx()
    drawStage(ctx, { box: BOX, media: HD, fit: 'cover', mirror: false, points: allVisible(33), skeleton: 'mediapipe33', colors: COLORS })
    expect(log.rects).toEqual([[0, 0, 400, 400]])
  })

  it('畫面外的點不畫：座標超出 0–1、vis < 0.5、被 cover 裁掉的點，連到它的線也不畫', () => {
    const points: (Keypoint | null)[] = Array.from({ length: 33 }, () => null)
    points[11] = { x: 0.5, y: 0.3, vis: 0.9 } // 左肩：看得到
    points[12] = { x: 0.6, y: 0.3, vis: 0.9 } // 右肩：看得到
    points[13] = { x: 1.05, y: 0.5, vis: 0.9 } // 左肘：在原始畫面外
    points[14] = { x: 0.6, y: 0.5, vis: 0.3 } // 右肘：可見度太低
    points[23] = { x: 0.1, y: 0.6, vis: 0.9 } // 左髖：contain 看得到，cover 被裁掉（x ≈ -84）
    const run = (fit: 'contain' | 'cover') => {
      const { ctx, log } = fakeCtx()
      drawStage(ctx, { box: BOX, media: HD, fit, mirror: false, points, skeleton: 'mediapipe33', colors: COLORS })
      return log
    }
    const contain = run('contain')
    expect(contain.dots).toHaveLength(3) // 11、12、23
    expect(contain.lines.filter((l) => l.color === COLORS.bone)).toHaveLength(2) // 11–12、11–23
    const cover = run('cover')
    expect(cover.dots).toHaveLength(2) // 只剩兩肩
    expect(cover.dots.every(([x, y]) => x >= 0 && x <= 400 && y >= 0 && y <= 400)).toBe(true)
    expect(cover.lines.filter((l) => l.color === COLORS.bone)).toHaveLength(1) // 只剩 11–12
    expect(cover.lines.flatMap((l) => [l.from[0], l.to[0]]).every((x) => x >= 0 && x <= 400)).toBe(true)
  })

  it('vis 或座標是 NaN 也不畫', () => {
    const video = videoRect(BOX, HD, 'contain')
    const clip = visibleRect(BOX, video)
    expect(projectPoints([{ x: Number.NaN, y: 0.5, vis: 1 }, { x: 0.5, y: 0.5, vis: Number.NaN }], BOX.w, video, clip, false)).toEqual([null, null])
  })

  it('鏡像只翻顯示：畫的位置對框的中線翻，輸入的點不變', () => {
    const points = Object.freeze([Object.freeze({ x: 0.25, y: 0.5, vis: 1 }), null])
    const before = structuredClone(points)
    const video = videoRect(BOX, HD, 'contain')
    const clip = visibleRect(BOX, video)
    const [plain] = projectPoints(points, BOX.w, video, clip, false)
    const [flipped] = projectPoints(points, BOX.w, video, clip, true)
    expect(plain).toEqual({ x: 100, y: 200 })
    expect(flipped).toEqual({ x: 300, y: 200 })
    expect(points).toEqual(before)
    // 元件：影片用 CSS 翻（-scale-x-100），畫布不翻（骨架已經畫在翻過的位置）
    const html = renderToStaticMarkup(<Stage points={points} mirror mediaSize={HD} />)
    expect(html).toMatch(/<video[^>]*class="[^"]*-scale-x-100/)
    expect(html).not.toMatch(/<canvas[^>]*-scale-x-100/)
    expect(renderToStaticMarkup(<Stage points={points} mediaSize={HD} />)).not.toContain('-scale-x-100')
  })

  it.each<[SkeletonKind, number]>([['mediapipe33', 33], ['coco17', 17]])('%s：每條骨架連線都畫得出來，加粗的手臂另外畫一次', (skeleton, n) => {
    const { ctx, log } = fakeCtx()
    const arm = BONES[skeleton].slice(1, 3)
    drawStage(ctx, { box: BOX, media: HD, fit: 'contain', mirror: false, points: allVisible(n), skeleton, colors: COLORS, highlight: arm, markers: [{ n: 1, idx: arm[0][1] }] })
    const bones = log.lines.filter((l) => l.color === COLORS.bone)
    expect(bones).toHaveLength(BONES[skeleton].length)
    expect(log.lines.filter((l) => l.color === COLORS.boneHi)).toHaveLength(2)
    expect(log.lines.filter((l) => l.color === COLORS.marks[0])).toHaveLength(1) // ① 的引線
    expect(Math.max(...BONES[skeleton].flat())).toBeLessThan(n)
  })
})
