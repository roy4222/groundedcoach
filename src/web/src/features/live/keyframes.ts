/**
 * 每一下的關鍵幀（ROY-781 第 3a 階段）：一下進行中留住候選幀，結算時才挑三張編成 JPEG，不是每幀都編。
 * - 候選幀：每 0.1 秒（幀的時間）把畫面縮小畫進一張 canvas（只畫、不編碼），最多留 6 秒；canvas 重複用，不一直開新的。
 * - 結算一下：照角色（`keyframeTimes`）挑最接近的候選幀拿出來，這一下結束前的候選幀都丟掉（下一下用不到），
 *   再非同步編成 JPEG：品質 0.8 起，大於 300,000 bytes 就降一級（後端上限，`LIVE_REP_LIMITS`）。
 * - 尺寸：長邊 640（後端的關鍵幀是 768，X18 量的大小約 16–19 KB），短邊至少 256、長邊最多 1568（Jev 的上限）；
 *   比例太扁、怎麼縮都放不進這個範圍就不留（這一下只看規則）。
 */
import { LIVE_REP_LIMITS } from '@contracts/live_rep'
import { KEYFRAME_ROLES, type KeyframeRole } from '@/lib/live/repJudge'

export const LONG_SIDE = 640
export const SAMPLE_SEC = 0.1
export const KEEP_SEC = 6
/** 挑幀時最多差幾秒（幀率很低時兩張候選幀隔比較久） */
export const PICK_TOLERANCE_SEC = 0.5
export const JPEG_QUALITY = [0.8, 0.7, 0.6, 0.5, 0.4] as const

/** 縮成關鍵幀的尺寸：長邊 640、短邊至少 256、長邊最多 1568；放不進去回 null。 */
export function fitSize(w: number, h: number): { w: number; h: number } | null {
  if (!(w > 0 && h > 0)) return null
  const { min_side, max_side } = LIVE_REP_LIMITS
  const long = Math.max(w, h)
  const short = Math.min(w, h)
  let scale = LONG_SIDE / long
  if (short * scale < min_side) scale = min_side / short
  const out = { w: Math.round(w * scale), h: Math.round(h * scale) }
  return Math.min(out.w, out.h) >= min_side && Math.max(out.w, out.h) <= max_side ? out : null
}

/** 照時間排好的候選幀裡，離 t 最近、而且差不到 tolerance 秒的那一個。 */
export function nearest<T extends { t: number }>(items: readonly T[], t: number, tolerance = PICK_TOLERANCE_SEC): T | null {
  let best: T | null = null
  for (const it of items) if (Math.abs(it.t - t) <= tolerance && (!best || Math.abs(it.t - t) < Math.abs(best.t - t))) best = it
  return best
}

export type Draw = (ctx: CanvasRenderingContext2D, w: number, h: number) => void
type Item = { t: number; canvas: HTMLCanvasElement }

/** 結算時拿出來的那幾張：encode 編成 JPEG（編不出合上限的那張就少），編完 canvas 還回去重複用；不編就 release。 */
export type Picked = { has: (role: KeyframeRole) => boolean; encode: () => Promise<Partial<Record<KeyframeRole, Blob>>>; release: () => void }

const toBlob = (canvas: HTMLCanvasElement, quality: number) => new Promise<Blob | null>((ok) => canvas.toBlob(ok, 'image/jpeg', quality))

async function jpeg(canvas: HTMLCanvasElement): Promise<Blob | null> {
  for (const q of JPEG_QUALITY) {
    const blob = await toBlob(canvas, q)
    if (blob && blob.size <= LIVE_REP_LIMITS.image_max_bytes) return blob
  }
  return null
}

export class FrameRing {
  private items: Item[] = []
  private spare: HTMLCanvasElement[] = []

  /** 收一幀（時間是這組的時間）：離上一張候選幀不到 0.1 秒就不畫；時間倒回去（新的一輪）先清空。 */
  push(t: number, size: { w: number; h: number }, draw: Draw) {
    const last = this.items.at(-1)
    if (last && t < last.t) this.clear()
    else if (last && t - last.t < SAMPLE_SEC) return
    const fit = fitSize(size.w, size.h)
    if (!fit) return
    this.prune(t - KEEP_SEC)
    const canvas = this.spare.pop() ?? document.createElement('canvas')
    if (canvas.width !== fit.w || canvas.height !== fit.h) Object.assign(canvas, { width: fit.w, height: fit.h })
    const ctx = canvas.getContext('2d')
    if (!ctx) return void this.spare.push(canvas)
    draw(ctx, fit.w, fit.h)
    this.items.push({ t, canvas })
  }

  /** 結算一下：照角色挑最接近的候選幀拿出來，這一下結束（times.top）之前的都丟掉。 */
  take(times: Record<KeyframeRole, number>): Picked {
    const picks = new Map<KeyframeRole, Item>()
    for (const role of KEYFRAME_ROLES) {
      const it = nearest(this.items, times[role])
      if (it) picks.set(role, it)
    }
    const taken = new Set(picks.values())
    this.items = this.items.filter((it) => !taken.has(it))
    this.prune(times.top)
    let released = false
    const release = () => {
      if (released) return
      released = true
      for (const it of taken) this.spare.push(it.canvas)
    }
    return {
      has: (role) => picks.has(role),
      release,
      encode: async () => {
        const out: Partial<Record<KeyframeRole, Blob>> = {}
        try {
          await Promise.all(
            [...picks].map(async ([role, it]) => {
              const blob = await jpeg(it.canvas)
              if (blob) out[role] = blob
            }),
          )
        } finally {
          release()
        }
        return out
      },
    }
  }

  prune(before: number) {
    while (this.items.length && this.items[0].t < before) this.spare.push(this.items.shift()!.canvas)
  }

  clear() {
    this.prune(Infinity)
  }

  get size() {
    return this.items.length
  }
}
