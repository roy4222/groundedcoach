import { useSyncExternalStore } from 'react'
import { getSetting, setSetting, subscribe, type SettingKey, type Settings } from '@/lib/settings'

/** C1c UserProfile 的 `user_id` 格式（後端拿它當資料夾名，不能有斜線或點）。 */
export const USER_ID_PATTERN = /^[a-z0-9_-]{3,64}$/
/** 三位示範使用者（C1c 範例檔）：新手、有肩傷的中階、老手。 */
export const DEMO_USER_IDS = ['demo_novice', 'demo_injured', 'demo_advanced'] as const

export function newUserId(): string {
  const { crypto } = globalThis
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  // 手機用區網的 http 開站不是安全來源，沒有 randomUUID；改用 getRandomValues（16 bytes → 32 個十六進位字）。
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('')
}

/** 不做登入：第一次開站產生隨機 userId 存進設定；已有合格的就沿用。回傳目前的 userId。 */
export function ensureUserId(): string {
  const current = getSetting('userId')
  if (USER_ID_PATTERN.test(current)) return current
  const id = newUserId()
  setSetting('userId', id)
  return id
}

/** 讀一個設定，設定改了（含別的分頁）就重新渲染。 */
export function useSetting<K extends SettingKey>(key: K): Settings[K] {
  return useSyncExternalStore(subscribe, () => getSetting(key))
}
