import { z } from 'zod'
import { LiveEvent } from '@contracts/live'

/**
 * 即時模式的事件：後端送的照 C1f（`@contracts/live` 的 LiveEvent）；這個檔只加前端自己的連線事件。
 */
export { LiveEvent }

/** 前端自己的事件：傳輸斷了（傳輸會自己用同一個 live_id 續接，接回來後端再送 hello）。 */
export type LinkLost = { type: 'link_lost'; reason: string }

/** 前端自己的事件：連不上、也不會再接（建立場次失敗、live_id 失效、範例檔讀不到）。這一組以 error 結束。 */
export type LinkFailed = { type: 'link_failed'; reason: string }

/** 傳輸交給畫面的事件：後端的事件，加上前端自己的連線事件。 */
export type FeedEvent = LiveEvent | LinkLost | LinkFailed

/**
 * 假傳輸重播的時間軸：每則照 C1f 的格式。跨則的規則（`LiveEventTimeline`）這裡不驗：
 * 前端自己的測試時間軸會故意違反（five_cues 一組 5 則提示，測前端的上限）。
 */
export const ReplayTimeline = z.array(LiveEvent).min(1)
