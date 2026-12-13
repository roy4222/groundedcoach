import type { SessionSnapshot } from './session'
import type strings from './strings'
import { fill } from './strings'

type T = Record<keyof typeof strings.en, string>

/** 低於這個幀率，動作快的時候會漏掉頂點或底部：即時次數只能參考。 */
export const LOW_FPS = 15

/** 幀率太低（骨架模型跑起來之後才算；還在載入時 fps 是 0，不算低）。 */
export function isLowFps(snap: Pick<SessionSnapshot, 'state' | 'stats'>): boolean {
  return snap.state === 'live' && snap.stats.fps > 0 && snap.stats.fps < LOW_FPS
}

/** 齒輪選單的效能一行：載入中、或「GPU · 24 fps · 每幀 18 ms」。 */
export function statsText(t: T, snap: Pick<SessionSnapshot, 'state' | 'stats'>): string {
  const { fps, msPerFrame, delegate } = snap.stats
  if (snap.state === 'starting') return t.statsLoading
  return fill(t.stats, { delegate: delegate ?? '—', fps: fps.toFixed(0), ms: msPerFrame == null ? '—' : msPerFrame.toFixed(0) })
}
