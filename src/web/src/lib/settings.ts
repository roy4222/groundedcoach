import { z } from 'zod'

/**
 * 前端設定：存在瀏覽器（localStorage，每個鍵一筆 JSON），不用重新部署就能切。
 * - 讀到壞值（手改、舊格式）回預設值，不丟錯；寫入不合格的值直接丟錯。
 * - 改了就通知 subscribe 的人；別的分頁改的也會通知（storage 事件）。
 * - 瀏覽器不給存時，改記在這個分頁的記憶體裡。
 */
const schemas = {
  /** mock：同源 Worker 回範例資料；live：打真後端；replay：播真後端跑過的紀錄 */
  mode: z.enum(['mock', 'live', 'replay']),
  /** live 模式的後端入口；空字串＝同源 */
  apiBase: z.string(),
  /** live 模式帶給後端守門用的通行碼 */
  accessCode: z.string(),
  /** 介面語言，預設英文 */
  lang: z.enum(['en', 'zh']),
  /** 不做登入；空字串＝還沒產生 */
  userId: z.string(),
  /** 同意把錄影與關鍵幀送雲端分析（即時頁、上傳頁共用；同意一次記在這個瀏覽器）。預設沒同意 */
  consentCloud: z.boolean(),
}

export type Settings = { [K in keyof typeof schemas]: z.infer<(typeof schemas)[K]> }
export type SettingKey = keyof Settings

/**
 * 沒設過時的資料來源。展示用的建置設 `VITE_GC_DEFAULT_MODE=live`（建置時寫進網站）就預設接真後端；
 * 沒設或值不對維持 mock（e2e、本機開發都是這個）。使用者在設定頁切過的照他切的。
 */
export function defaultMode(env: unknown): Settings['mode'] {
  const parsed = schemas.mode.safeParse(env)
  return parsed.success ? parsed.data : 'mock'
}

export const DEFAULT_SETTINGS: Readonly<Settings> = Object.freeze({
  mode: defaultMode(import.meta.env.VITE_GC_DEFAULT_MODE),
  apiBase: '',
  accessCode: '',
  lang: 'en',
  userId: '',
  consentCloud: false,
})

export const SETTING_KEYS = Object.keys(schemas) as SettingKey[]

const PREFIX = 'gc.settings.'
const listeners = new Set<(key: SettingKey) => void>()
/** 瀏覽器存不進去時的備援；寫進瀏覽器成功或別的分頁改了就清掉。 */
const fallback = new Map<SettingKey, string>()
let listeningToOtherTabs = false

function browserStorage(): Storage | undefined {
  try {
    return globalThis.localStorage ?? undefined
  } catch {
    return undefined // 封鎖 cookie 時，連讀 localStorage 都會丟錯
  }
}

function isSettingKey(key: string): key is SettingKey {
  return Object.hasOwn(schemas, key)
}

function readRaw(key: SettingKey): string | null {
  const kept = fallback.get(key)
  if (kept !== undefined) return kept
  try {
    return browserStorage()?.getItem(PREFIX + key) ?? null
  } catch {
    return null
  }
}

function notify(key: SettingKey) {
  for (const listener of [...listeners]) listener(key)
}

export function getSetting<K extends SettingKey>(key: K): Settings[K] {
  const raw = readRaw(key)
  if (raw === null) return DEFAULT_SETTINGS[key]
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return DEFAULT_SETTINGS[key]
  }
  const parsed = schemas[key].safeParse(value)
  return parsed.success ? (parsed.data as Settings[K]) : DEFAULT_SETTINGS[key]
}

export function setSetting<K extends SettingKey>(key: K, value: Settings[K]): void {
  const raw = JSON.stringify(schemas[key].parse(value))
  const storage = browserStorage()
  try {
    if (!storage) throw new Error('no localStorage')
    storage.setItem(PREFIX + key, raw)
    fallback.delete(key)
  } catch {
    fallback.set(key, raw)
  }
  notify(key)
}

function onOtherTab(event: Event) {
  const { key } = event as StorageEvent
  if (key === null) {
    // 別的分頁 clear()：每個鍵都可能變了
    fallback.clear()
    SETTING_KEYS.forEach(notify)
    return
  }
  if (!key.startsWith(PREFIX)) return
  const name = key.slice(PREFIX.length)
  if (!isSettingKey(name)) return
  fallback.delete(name)
  notify(name)
}

/** 記下「已經做過 mock→live 遷移」的鍵；不在 gc.settings. 底下，不是設定、設定頁也不列。 */
export const LIVE_DEFAULT_MIGRATED = 'gc.migrated.live-default-1'

/**
 * 一次性遷移（ROY-811）：coach.roy422.dev 以前是 Worker 上的 mock 站，12/14 起改接真後端、建置預設 live。
 * 在這個網址開過舊站的瀏覽器存著 mode=mock，會一直停在 mock（結尾永遠是範例報告）。
 * 建置預設是 live 時，清掉舊的 mock 一次並記下已遷移；之後使用者自己在設定頁切回 mock 照他切的。
 * 建置預設不是 live（本機開發、e2e、workers.dev 的 mock 站）什麼都不做。回傳有沒有清掉舊的 mock。
 */
export function migrateStoredMode(defaults: Pick<Settings, 'mode'> = DEFAULT_SETTINGS, storage: Storage | undefined = browserStorage()): boolean {
  if (defaults.mode !== 'live' || !storage) return false
  try {
    if (storage.getItem(LIVE_DEFAULT_MIGRATED) !== null) return false
    const stale = storage.getItem(PREFIX + 'mode') === JSON.stringify('mock')
    if (stale) storage.removeItem(PREFIX + 'mode')
    storage.setItem(LIVE_DEFAULT_MIGRATED, '1')
    return stale
  } catch {
    return false // 瀏覽器不給讀寫：照預設值走，不擋載入
  }
}

migrateStoredMode()

/** 訂閱設定變更，回傳取消訂閱的函式。可直接給 React 的 useSyncExternalStore 用。 */
export function subscribe(listener: (key: SettingKey) => void): () => void {
  listeners.add(listener)
  if (!listeningToOtherTabs && typeof window !== 'undefined') {
    window.addEventListener('storage', onOtherTab)
    listeningToOtherTabs = true
  }
  return () => {
    listeners.delete(listener)
  }
}
