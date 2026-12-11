import { useSyncExternalStore } from 'react'
import { z } from 'zod'

/**
 * 即時模式的設定（設定頁的「即時模式」區塊改、即時頁讀）。存在瀏覽器 `gc.live.settings`，一筆 JSON。
 * 跟 `lib/settings.ts` 分開存，免得改到全站共用的設定表。讀到壞值回預設值。
 */
export const FPS_CHOICES = [5, 10, 15] as const
export const LONG_EDGE_CHOICES = [320, 480, 640] as const

const Schema = z.object({
  /** `auto` 或傳輸的 id */
  transport: z.string().min(1).catch('auto'),
  fps: z.number().int().min(1).max(30).catch(10),
  longEdge: z.number().int().min(160).max(1280).catch(480),
})

export type LiveSettings = z.infer<typeof Schema>

export const DEFAULT_LIVE_SETTINGS: Readonly<LiveSettings> = Object.freeze({ transport: 'auto', fps: 10, longEdge: 480 })

const KEY = 'gc.live.settings'
const listeners = new Set<() => void>()
let cached: { raw: string | null; value: LiveSettings } | null = null
let memory: string | null = null

function readRaw(): string | null {
  try {
    return globalThis.localStorage?.getItem(KEY) ?? memory
  } catch {
    return memory
  }
}

export function getLiveSettings(): LiveSettings {
  const raw = readRaw()
  if (cached && cached.raw === raw) return cached.value
  let value: LiveSettings = DEFAULT_LIVE_SETTINGS
  try {
    if (raw !== null) value = Schema.parse({ ...DEFAULT_LIVE_SETTINGS, ...JSON.parse(raw) })
  } catch {
    // 壞的 JSON：用預設值
  }
  cached = { raw, value }
  return value
}

export function setLiveSettings(patch: Partial<LiveSettings>): void {
  const raw = JSON.stringify(Schema.parse({ ...getLiveSettings(), ...patch }))
  memory = raw
  try {
    globalThis.localStorage?.setItem(KEY, raw)
  } catch {
    // 瀏覽器不給存：記在這個分頁
  }
  for (const l of [...listeners]) l()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useLiveSettings(): LiveSettings {
  return useSyncExternalStore(subscribe, getLiveSettings)
}
