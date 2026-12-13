/** HUD 元件的純函式（不碰 React，vitest 直接測）：曲線路徑與快取、小卡捲動。 */

// ── 角度曲線 ──
/** v 是 null＝那一刻看不到（曲線斷開）。 */
export type CurvePoint = { t: number; v: number | null }
export type CurveWindow = { t0: number; t1: number; yMin: number; yMax: number }
export type CurveGeometry = { line: string; area: string }
/** viewBox 寬；畫面寬度靠 preserveAspectRatio="none" 拉，所以元件變寬變窄路徑不用重算。 */
export const CURVE_W = 600

/** 線和線下的填色：只畫視窗內的點，看不到的地方斷開。 */
export function curveGeometry(points: readonly CurvePoint[], win: CurveWindow, h: number): CurveGeometry {
  const sx = CURVE_W / Math.max(1e-3, win.t1 - win.t0)
  const sy = (h - 20) / Math.max(1e-3, win.yMax - win.yMin)
  let line = ''
  let area = ''
  let last = 0
  let pen = false
  for (const p of points) {
    if (p.v === null || p.t < win.t0 || p.t > win.t1) {
      if (pen) area += `L${last},${h}Z`
      pen = false
      continue
    }
    const x = +((p.t - win.t0) * sx).toFixed(1)
    const y = +(h - 6 - (p.v - win.yMin) * sy).toFixed(1)
    line += `${pen ? 'L' : 'M'}${x},${y}`
    area += `${pen ? '' : `M${x},${h}`}L${x},${y}`
    last = x
    pen = true
  }
  return { line, area: pen ? `${area}L${last},${h}Z` : area }
}

/** 一個曲線元件一份：同一個 points 陣列、同樣的視窗和高度就回上一次那份（同一個物件），不重算。 */
export function curveCache() {
  let last: { points: readonly CurvePoint[]; key: string; geom: CurveGeometry } | null = null
  return (points: readonly CurvePoint[], win: CurveWindow, h: number): CurveGeometry => {
    const key = `${win.t0}|${win.t1}|${win.yMin}|${win.yMax}|${h}`
    if (last?.points !== points || last.key !== key) last = { points, key, geom: curveGeometry(points, win, h) }
    return last.geom
  }
}

// ── 每下小卡列 ──
/**
 * 把小卡捲進列裡；已經整張看得到就不動（列要是 position: relative，offsetLeft 才是相對列）。
 * 盡量放在列的中間；有給 starts（每張卡的左緣）就改停在某張卡的左緣，左邊不會切到半張卡：
 * 在「這張整張看得到」的停點裡挑最靠中間的，一樣近就挑左邊那個（多露出前面做完的幾下）。
 * 捲到最右邊時瀏覽器把位置夾在最大值；列寬剛好放整數張（RepStrip 的卡寬）時，最大值也是某張卡的左緣。
 */
export function revealCard(
  strip: { scrollLeft: number; clientWidth: number; scrollTo(o: ScrollToOptions): void },
  card: { offsetLeft: number; offsetWidth: number } | null,
  starts: readonly number[] = [],
) {
  if (!card) return
  const { scrollLeft: s, clientWidth: w } = strip
  const right = card.offsetLeft + card.offsetWidth
  // offsetLeft 是整數、scrollLeft 可以有小數：差不到 1 px 算看得到，不為了半個像素再捲一次
  if (card.offsetLeft >= s - 0.5 && right <= s + w + 0.5) return
  const center = card.offsetLeft - (w - card.offsetWidth) / 2
  const fits = starts.filter((x) => x <= card.offsetLeft && x + w >= right)
  const left = fits.length ? fits.reduce((a, b) => (Math.abs(b - center) < Math.abs(a - center) ? b : a)) : center
  strip.scrollTo({ left: Math.max(0, left), behavior: 'smooth' })
}
