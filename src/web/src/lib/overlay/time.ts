/**
 * 時間 → 動作進度，與軌跡的「已播放／還沒播」切分。時間都來自分析畫面的播放頭，不另外對時。
 */

export type PhaseName = 'ascent' | 'top' | 'descent' | 'bottom'
export type RepTiming = {
  t_start: number
  t_end: number
  phases: readonly { name: PhaseName; t_start: number; t_end: number }[]
}

const MOVING: ReadonlySet<PhaseName> = new Set(['ascent', 'descent'])

/**
 * 這一下在時間 t 的動作進度（0–1）：起點 0、終點 1，中間照每下的階段時間分段，所以每個人的節奏都對得上。
 * 會動的階段（ascent、descent）照順序平分進度（兩段時第一段 0→0.5、第二段 0.5→1），停住的階段（top、bottom）
 * 和階段之間的空檔進度不動。只偵測到一段會動的階段時，它在這一下的前半就當去程（0→0.5）、在後半就當回程（0.5→1）。
 * 沒有可用的階段時，整下照時間線性走。t 在這一下之前是 0、之後是 1。
 * 前提：動作檔的折返姿勢在進度 0.5（bicep_curl：0＝底部、0.5＝頂點，1 回到 0）。
 */
export function timeToPhase(t: number, rep: RepTiming): number {
  const { t_start: a, t_end: b } = rep
  if (!(t > a)) return 0
  if (!(t < b)) return 1
  const moving = [...rep.phases]
    .filter((p) => MOVING.has(p.name) && p.t_end > p.t_start)
    .sort((p, q) => p.t_start - q.t_start)
  if (!moving.length) return b > a ? (t - a) / (b - a) : 1
  const only = moving.length === 1 ? moving[0]! : null
  const ranges: [number, number][] = only
    ? [only.t_start - a <= b - only.t_end ? [0, 0.5] : [0.5, 1]]
    : moving.map((_, i) => [i / moving.length, (i + 1) / moving.length])
  let progress = ranges[0]![0]
  for (const [i, p] of moving.entries()) {
    const [p0, p1] = ranges[i]!
    if (t <= p.t_start) return progress
    if (t < p.t_end) return p0 + ((p1 - p0) * (t - p.t_start)) / (p.t_end - p.t_start)
    progress = p1
  }
  return progress
}

export type TrackPoint = { t_sec: number; x: number; y: number }

/**
 * 一段軌跡（t0–t1）在時間 t 切成兩半：played＝已播放（含 t 那一點，內插）、rest＝還沒播（從 t 那一點接下去），
 * now＝t 那一點（t 在這段之前或之後都是 null）。點要照 t_sec 遞增（C1 合約保證）。
 */
export function splitTrack(
  points: readonly TrackPoint[],
  t0: number,
  t1: number,
  t: number,
): { played: TrackPoint[]; rest: TrackPoint[]; now: TrackPoint | null } {
  const span = points.filter((p) => p.t_sec >= t0 && p.t_sec <= t1)
  if (!span.length) return { played: [], rest: [], now: null }
  const first = span[0]!
  const last = span[span.length - 1]!
  if (t < first.t_sec) return { played: [], rest: span, now: null }
  if (t > last.t_sec) return { played: span, rest: [], now: null }
  if (t === last.t_sec) return { played: span, rest: [], now: last }
  const i = span.findIndex((p) => p.t_sec > t)
  const a = span[i - 1]!
  const b = span[i]!
  const w = (t - a.t_sec) / (b.t_sec - a.t_sec)
  const now = { t_sec: t, x: a.x + (b.x - a.x) * w, y: a.y + (b.y - a.y) * w }
  return { played: [...span.slice(0, i), now], rest: [now, ...span.slice(i)], now }
}
