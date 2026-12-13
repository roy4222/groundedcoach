/**
 * One Euro 濾波（Casiez、Roussel、Vogel 2012，https://gery.casiez.net/1euro/）：動得慢時多平滑（去抖），動得快時少平滑（不拖影）。
 * 參數沿用原型（prototype-app/pose.ts）：座標是 0–1 的畫面比例，minCutoff 1.2 Hz、beta 8、dCutoff 1 Hz。
 */
import type { Landmark, PoseFrame } from '../types'

export type OneEuroParams = { minCutoff: number; beta: number; dCutoff: number }

export const ONE_EURO_DEFAULTS: OneEuroParams = { minCutoff: 1.2, beta: 8, dCutoff: 1 }

/** 截止頻率 cutoff（Hz）、間隔 dt（秒）時的指數平滑係數。 */
const alpha = (cutoff: number, dt: number) => 1 / (1 + 1 / (2 * Math.PI * cutoff * dt))

export class OneEuroFilter {
  private x: number | null = null
  private dx = 0
  private t = 0
  private readonly params: OneEuroParams

  constructor(params: OneEuroParams = ONE_EURO_DEFAULTS) {
    this.params = params
  }

  /** v 是新值，t 是秒；回平滑後的值。 */
  filter(v: number, t: number): number {
    if (this.x === null) {
      this.x = v
      this.t = t
      return v
    }
    const dt = Math.max(1e-3, t - this.t)
    this.t = t
    this.dx += alpha(this.params.dCutoff, dt) * ((v - this.x) / dt - this.dx)
    this.x += alpha(this.params.minCutoff + this.params.beta * Math.abs(this.dx), dt) * (v - this.x)
    return this.x
  }
}

/** 33 點各自平滑 x、y；vis 不動。這幀沒人（p 是 null）就清空，下次有人從頭開始。 */
export class PoseSmoother {
  private filters: OneEuroFilter[] = []
  private readonly params: OneEuroParams

  constructor(params: OneEuroParams = ONE_EURO_DEFAULTS) {
    this.params = params
  }

  apply(frame: PoseFrame): PoseFrame {
    if (!frame.p) {
      this.reset()
      return frame
    }
    const p = frame.p.map(([x, y, vis], i): Landmark => {
      const fx = (this.filters[2 * i] ??= new OneEuroFilter(this.params))
      const fy = (this.filters[2 * i + 1] ??= new OneEuroFilter(this.params))
      return [fx.filter(x, frame.t), fy.filter(y, frame.t), vis]
    })
    return { t: frame.t, p }
  }

  reset() {
    this.filters = []
  }
}
