import { useEffect } from 'react'

/**
 * 讓螢幕不熄（Screen Wake Lock）：錄影與休息倒數時手上拿著啞鈴，不能讓手機自己鎖屏。
 * 不支援或被拒（省電模式、沒有使用者手勢）都不報錯：回前景或下次點畫面時重拿。
 * 切到背景時瀏覽器會自己放掉，回前景再拿。各手機的實況看 X17。
 */
type Sentinel = {
  release: () => Promise<void> | void
  addEventListener?: (type: 'release', listener: () => void) => void
}

export type WakeLockEnv = {
  wakeLock?: { request: (type: 'screen') => Promise<Sentinel> }
  doc?: Pick<Document, 'visibilityState' | 'addEventListener' | 'removeEventListener'>
}

function browserEnv(): WakeLockEnv {
  return {
    wakeLock: globalThis.navigator?.wakeLock,
    doc: typeof document === 'undefined' ? undefined : document,
  }
}

function quietRelease(sentinel: Sentinel) {
  Promise.resolve()
    .then(() => sentinel.release())
    .catch(() => {})
}

/** 拿住螢幕鎖；回傳放開的函式。 */
export function holdWakeLock(env: WakeLockEnv = browserEnv()): () => void {
  const { wakeLock, doc } = env
  if (!wakeLock) return () => {}
  let sentinel: Sentinel | null = null
  let pending = false
  let active = true

  const acquire = async () => {
    if (!active || sentinel || pending || doc?.visibilityState === 'hidden') return
    pending = true
    try {
      const got = await wakeLock.request('screen')
      if (!active) return quietRelease(got)
      sentinel = got
      got.addEventListener?.('release', () => {
        if (sentinel === got) sentinel = null
      })
    } catch {
      // 被拒：不報錯，畫面照常；回前景或下次點畫面再試
    } finally {
      pending = false
    }
  }
  const onVisibility = () => {
    if (doc?.visibilityState === 'visible') void acquire()
  }
  const onTap = () => void acquire()

  doc?.addEventListener('visibilitychange', onVisibility)
  doc?.addEventListener('pointerdown', onTap)
  void acquire()

  return () => {
    active = false
    doc?.removeEventListener('visibilitychange', onVisibility)
    doc?.removeEventListener('pointerdown', onTap)
    if (sentinel) quietRelease(sentinel)
    sentinel = null
  }
}

/** active 為真時讓螢幕不熄；變假或卸載就放開。 */
export function useWakeLock(active = true): void {
  useEffect(() => (active ? holdWakeLock() : undefined), [active])
}
