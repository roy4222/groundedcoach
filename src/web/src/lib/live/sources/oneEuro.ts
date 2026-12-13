/**
 * One Euro 平滑（Casiez、Roussel、Vogel 2012，https://gery.casiez.net/1euro/）：動得慢時多平滑（去抖），動得快時少平滑（不拖影）。
 * 參數沿用原型（prototype-app/pose.ts）：座標是 0–1 的畫面比例，minCutoff 1.2 Hz、beta 8、dCutoff 1 Hz。
 */
import type { Landmark, PoseFrame } from '../types'

const MIN_CUTOFF = 1.2
const BETA = 8
const D_CUTOFF = 1

/** 截止頻率 cutoff（Hz）、間隔 dt（秒）時的指數平滑係數 */
const alpha = (cutoff: number, dt: number) => 1 / (1 + 1 / (2 * Math.PI * cutoff * dt))

/** 一個數值的 One Euro：回傳的函式吃（新值, 秒），回平滑後的值。 */
export function oneEuro(): (v: number, t: number) => number {
  let x: number | null = null
  let dx = 0
  let last = 0
  return (v, t) => {
    const dt = Math.max(1e-3, t - last)
    last = t
    if (x === null) return (x = v)
    dx += alpha(D_CUTOFF, dt) * ((v - x) / dt - dx)
    x += alpha(MIN_CUTOFF + BETA * Math.abs(dx), dt) * (v - x)
    return x
  }
}

/** 33 點各自平滑 x、y，vis 不動。這幀沒人（p 是 null）就清空，下次有人從頭開始。 */
export class PoseSmoother {
  private filters: ((v: number, t: number) => number)[] = []

  apply({ t, p }: PoseFrame): PoseFrame {
    if (!p) {
      this.reset()
      return { t, p }
    }
    const f = (k: number) => (this.filters[k] ??= oneEuro())
    return { t, p: p.map(([x, y, vis], i): Landmark => [f(2 * i)(x, t), f(2 * i + 1)(y, t), vis]) }
  }

  reset() {
    this.filters = []
  }
}
