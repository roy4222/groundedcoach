import { z } from 'zod'

/**
 * 即時模式的事件格式。
 *
 * 草案：照 ROY-623（C1f）票面「下行事件」那一段寫的。C1f 合併後改成 import `@contracts/live`，
 * 這個檔只留 `link_lost`（前端自己的連線事件，不是後端送的）。
 */
const CueText = z.object({ en: z.string().min(1), zh: z.string().min(1) })
/** 一個關鍵點：(y, x, score)，順序沿用期中 `schema.py`（COCO 17 點）。 */
const Keypoint = z.tuple([z.number(), z.number(), z.number()])

export const LiveEventSchema = z.discriminatedUnion('type', [
  z.object({ type: z.literal('hello'), live_id: z.string().min(1), exercise: z.string().optional() }),
  /** 這一組目前做了幾下（累計值，不是增量） */
  z.object({ type: z.literal('rep_counted'), count: z.number().int().min(0) }),
  /** 重大錯誤提示：後端只報規則算得出的、同一個錯連續 2 下才報，一組最多 3 則 */
  z.object({
    type: z.literal('cue'),
    severity: z.string().min(1),
    rule_id: z.string().min(1),
    text: CueText,
    value: z.number().nullable().optional(),
  }),
  z.object({ type: z.literal('keypoints'), points: z.array(Keypoint).length(17) }),
  z.object({ type: z.literal('set_end'), session_id: z.string().min(1) }),
  z.object({ type: z.literal('report_ready'), session_id: z.string().min(1) }),
  z.object({ type: z.literal('set_discarded'), reason: z.string() }),
  /** 後端一陣子沒收到影像 */
  z.object({ type: z.literal('stalled') }),
  z.object({ type: z.literal('closed'), reason: z.string() }),
  z.object({ type: z.literal('stats'), frames_received: z.number().int().min(0), frames_dropped: z.number().int().min(0) }),
  z.object({ type: z.literal('error'), code: z.string(), message: z.string() }),
])

export type LiveEvent = z.infer<typeof LiveEventSchema>

/** 前端自己的事件：傳輸斷了（傳輸會自己重連，連上後後端再送 hello）。 */
export type LinkLost = { type: 'link_lost'; reason: string }

/** 傳輸交給畫面的事件：後端的事件，加上前端自己的斷線事件。 */
export type FeedEvent = LiveEvent | LinkLost

/** 範例時間軸：`at_ms` 是從開始算的毫秒數。 */
export const TimelineSchema = z.object({
  exercise: z.string(),
  description: z.string(),
  events: z.array(z.object({ at_ms: z.number().min(0), event: LiveEventSchema })),
})

export type Timeline = z.infer<typeof TimelineSchema>
