/**
 * 每一下的關鍵幀（ROY-781 第 3a 階段）：一下進行中留住候選幀，結算時才挑三張編成 JPEG，不是每幀都編。
 * - 候選幀：把畫面縮小畫進一張 canvas（只畫、不編碼）；canvas 重複用，不一直開新的。
 * - 留多少（ROY-793，#127 審查 P2-2：每張 640x360 RGBA 約 0.92 MB，以前一直留 6 秒約 60 張、55 MB，手機吃不消）：
 *   - 一下正在做：最近 1 秒每 0.1 秒一張（top＝這一下結束，結算時才過 0.5–0.6 秒）；更早的變疏，照時間每 0.3 秒一格、
 *     每格留一張（ROY-794：不看相鄰兩張差多少，幀率低也一樣），往回最多 6 秒（慢的一下：舉 2 秒＋放 4 秒），最多 29 張。
 *     bottom、mid 在更早，挑到的最多差（0.3 秒＋兩張候選幀的間隔）的一半：每秒 8 幀以上不超過 0.25 秒。
 *   - 沒有一下在做：只留最近 1.5 秒（下一下開始前那一小段）。「沒有一下在做」＝在起點（或看不到人），而且上一下結算之後
 *     還沒動過（或在起點停了 3 秒以上）。只看「在起點」不夠：一下放回起點後要再等約 0.5 秒才結算，那時這一下的到位、出力段早就超過 1.5 秒。
 *   - 不管怎麼算最多 30 張；還回來的 canvas 最多留 4 張重複用，多的把寬高設 0 釋放像素（iOS Safari 不會馬上回收）。
 * - 結算一下：照角色（`keyframeTimes`）挑最接近的候選幀拿出來，這一下結束前的候選幀都丟掉（下一下用不到），
 *   再非同步編成 JPEG：品質 0.8 起，大於 300,000 bytes 就降一級（後端上限，`LIVE_REP_LIMITS`）。
 * - 尺寸：長邊 640（後端的關鍵幀是 768，X18 量的大小約 16–19 KB），短邊至少 256、長邊最多 1568（Jev 的上限）；
 *   比例太扁、怎麼縮都放不進這個範圍就不留（這一下只看規則）。
 */
import { LIVE_REP_LIMITS } from '@contracts/live_rep'
import { KEYFRAME_ROLES, type KeyframeRole } from '@/lib/live/repJudge'

export const LONG_SIDE = 640
export const SAMPLE_SEC = 0.1
/** 一下正在做時最多往回留幾秒 */
export const KEEP_SEC = 6
/** 沒有一下在做時只留幾秒 */
export const IDLE_KEEP_SEC = 1.5
/** 在起點停這麼久就算沒有一下在做（動了沒做成一下、不會結算的時候） */
export const REST_IDLE_SEC = 3
/** 最近這麼久每 SAMPLE_SEC 一張；更早的每 SPARSE_SEC 秒一格、每格一張 */
export const DENSE_SEC = 1
export const SPARSE_SEC = 0.3
/** 候選幀最多幾張（硬上限；照格子留最多 29 張，正常碰不到） */
export const MAX_FRAMES = 30
/** 還回來的 canvas 最多留幾張重複用 */
export const MAX_SPARE = 4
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

/** 結算時拿出來的那幾張（times：挑到的候選幀的時間）：encode 編成 JPEG（編不出合上限的那張就少），編完 canvas 還回去重複用；不編就 release。 */
export type Picked = {
  has: (role: KeyframeRole) => boolean
  times: Partial<Record<KeyframeRole, number>>
  encode: () => Promise<Partial<Record<KeyframeRole, Blob>>>
  release: () => void
}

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
  /** 上一下結算（take）之後動過（不在起點） */
  private moved = false
  /** 這次在起點從什麼時候開始；不在起點是 null */
  private restFrom: number | null = null

  /**
   * 收一幀（時間是這組的時間）：離上一張候選幀不到 0.1 秒就不畫；時間倒回去（新的一輪）先清空。
   * resting：這一幀在起點（或看不到人）。上一下結算之後沒動過、或在起點停了 REST_IDLE_SEC 秒，就只留最近 IDLE_KEEP_SEC 秒。
   */
  push(t: number, size: { w: number; h: number }, draw: Draw, resting = false) {
    const last = this.items.at(-1)
    if (last && t < last.t) this.clear()
    if (resting) this.restFrom ??= t
    else [this.moved, this.restFrom] = [true, null]
    if (last && t >= last.t && t - last.t < SAMPLE_SEC) return
    const fit = fitSize(size.w, size.h)
    if (!fit) return
    const idle = resting && (!this.moved || t - this.restFrom! >= REST_IDLE_SEC)
    this.prune(t - (idle ? IDLE_KEEP_SEC : KEEP_SEC))
    this.thin(t - DENSE_SEC)
    while (this.items.length >= MAX_FRAMES) this.recycle(this.items.shift()!.canvas)
    const canvas = this.spare.pop() ?? document.createElement('canvas')
    if (canvas.width !== fit.w || canvas.height !== fit.h) Object.assign(canvas, { width: fit.w, height: fit.h })
    const ctx = canvas.getContext('2d')
    if (!ctx) return void this.recycle(canvas)
    draw(ctx, fit.w, fit.h)
    this.items.push({ t, canvas })
  }

  /**
   * 結算一下：照角色挑最接近的候選幀拿出來，這一下結束（times.top）之前的都丟掉。
   * ROY-796：到位就先送 peak 時只有部分角色（彎舉是 bottom、mid）：只挑給了的，丟掉最晚那個角色之前的。
   */
  take(times: Partial<Record<KeyframeRole, number>>): Picked {
    const picks = new Map<KeyframeRole, Item>()
    for (const role of KEYFRAME_ROLES) {
      const t = times[role]
      const it = t === undefined ? null : nearest(this.items, t)
      if (it) picks.set(role, it)
    }
    const taken = new Set(picks.values())
    this.items = this.items.filter((it) => !taken.has(it))
    this.prune(Math.max(...KEYFRAME_ROLES.map((role) => times[role] ?? -Infinity)))
    this.moved = false
    let released = false
    const release = () => {
      if (released) return
      released = true
      for (const it of taken) this.recycle(it.canvas)
    }
    return {
      has: (role) => picks.has(role),
      times: Object.fromEntries([...picks].map(([role, it]) => [role, it.t])),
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
    while (this.items.length && this.items[0].t < before) this.recycle(this.items.shift()!.canvas)
  }

  /** 這一下結算了，關鍵幀早在到位時送過（ROY-796 peak）：這一下結束之前的候選幀都用不到了，和 take 一樣當作結算過。 */
  settled(end: number) {
    this.prune(end)
    this.moved = false
  }

  /**
   * 比 edge 早的候選幀變疏：照時間切成 SPARSE_SEC 秒一格（從 0 秒算起，格子不會動），每格只留最早的那張。
   * 不看相鄰兩張差多少（ROY-794）：以前「拿掉後前後兩張還差不到 0.3 秒才拿」在每秒 12、13 幀（兩張差 0.167、0.154 秒）
   * 一張都拿不掉，硬上限先砍最舊的，只往回約 5 秒。照格子留：最近 1 秒最多 10 張＋更早 5 秒最多 18 格＋新的 1 張＝29 張，
   * 不管幀率都碰不到硬上限，往回 6 秒都在。
   */
  private thin(edge: number) {
    let cell = NaN
    const kept: Item[] = []
    for (const it of this.items) {
      const c = Math.floor(it.t / SPARSE_SEC)
      if (it.t < edge && c === cell) this.recycle(it.canvas)
      else kept.push(it)
      cell = c
    }
    this.items = kept
  }

  /** canvas 還回來：留幾張重複用，多的把寬高設 0（像素馬上釋放）。 */
  private recycle(canvas: HTMLCanvasElement) {
    if (this.spare.length < MAX_SPARE) this.spare.push(canvas)
    else Object.assign(canvas, { width: 0, height: 0 })
  }

  clear() {
    this.prune(Infinity)
    this.moved = false
    this.restFrom = null
  }

  get size() {
    return this.items.length
  }
}
