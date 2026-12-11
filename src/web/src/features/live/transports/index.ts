import type { Mode } from '@/lib/api/source'
import type { Lang } from '@/lib/i18n'
import { collectPlugins } from '../plugins'
import type { FeedEvent } from '../protocol'

/**
 * 傳輸外掛點：`transports/<名>.ts` 預設匯出 TransportDef 就自動出現（設定頁的選單、自動挑選都會看到）。
 * 傳輸只負責「把影像送出去、把事件收回來」；次數、提示怎麼顯示是 cues／overlays 的事。
 * 傳輸檔只能 `import type` 這個檔（這個檔會 import 所有傳輸檔，不能互相執行期 import）。
 */
export type TransportOptions = {
  exercise: string
  /** 每秒送幾張 */
  fps: number
  /** 影像長邊縮到幾像素 */
  longEdge: number
  /** 網址的查詢字串（假傳輸用來選範例、調速度） */
  params: URLSearchParams
}

export type TransportStats = {
  framesSent: number
  /** 送出佇列壅塞時丟掉的舊影格 */
  framesDropped: number
  /** 最近兩秒實際送出的每秒張數 */
  fps: number
  reconnects: number
  eventsReceived: number
  frameSize: { width: number; height: number } | null
  /** 現在實際送影像的傳輸 id（自動挑選的傳輸會在 webrtc、ws_jpeg 之間換）；畫面標示用 */
  transport?: string
  /** WebRTC 選上的路：direct＝直連、relay＝經 TURN；還不知道是 null */
  path?: 'direct' | 'relay' | null
}

export type LiveTransport = {
  /** 開始送影像、收事件；斷線時送 `link_lost`，自己重連 */
  start(stream: MediaStream, onEvent: (event: FeedEvent) => void): void
  /** 停止。`suspend`＝切到背景：只關連線，後端的場次留著，回前景用同一場續接（D8d4） */
  stop(reason?: 'suspend'): void
  stats(): TransportStats
}

export type TransportDef = {
  id: string
  label: Record<Lang, string>
  /** 自動挑選時大的優先（WebRTC 之後會比 WebSocket 大） */
  priority: number
  /** 只在 mock 模式用（不連網路的假傳輸） */
  mockOnly?: boolean
  isSupported(): boolean
  create(opts: TransportOptions): LiveTransport
}

function isTransportDef(value: unknown): value is TransportDef {
  const def = value as Partial<TransportDef> | null
  return (
    typeof def?.id === 'string' &&
    typeof def.isSupported === 'function' &&
    typeof def.create === 'function' &&
    typeof def.priority === 'number'
  )
}

export function collectTransports(modules: Record<string, unknown>): TransportDef[] {
  return collectPlugins('transports', modules, (_file, def) => (isTransportDef(def) ? def : null))
}

export const transports = collectTransports(
  import.meta.glob(['./*.ts', '!./index.ts', '!./*.test.ts'], { eager: true, import: 'default' }),
)

/**
 * 挑傳輸：設定指定了而且這個瀏覽器支援就用它；否則自動挑。
 * 自動：mock 模式用假傳輸（不連網路）；其他模式在支援的傳輸裡挑 priority 最大的。
 */
export function pickTransport(defs: TransportDef[], choice: string, mode: Mode): TransportDef | null {
  const supported = defs.filter((d) => d.isSupported())
  const chosen = supported.find((d) => d.id === choice)
  if (chosen) return chosen
  const pool = mode === 'mock' ? supported.filter((d) => d.mockOnly) : supported.filter((d) => !d.mockOnly)
  return [...pool].sort((a, b) => b.priority - a.priority)[0] ?? null
}
