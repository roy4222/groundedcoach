import { ReplayTimeline, type FeedEvent, type LiveEvent } from '../protocol'
import type { TransportDef } from './index'

/**
 * 假傳輸：在瀏覽器裡照時間重播事件時間軸，不連網路、不送影像（mock 模式預設用它）。
 * 時間軸：C1f 的範例（contracts/fixtures/live_event/ 的 bicep_curl_10reps、ws_resume_discarded），
 * 加上前端自己測試用的（../fixtures/：five_cues 故意一組 5 則提示，測前端的上限）。照每則的 `t`（秒）重播。
 * 網址查詢字串：`fixture=<檔名>`（預設 bicep_curl_10reps）、`speed=<倍速>`（預設 1）。
 * 切到背景就停在那裡；回前景先送續接的 hello（resumed、目前的組數與次數），再接著播剩下的。
 */
const files: Record<string, () => Promise<unknown>> = {
  ...import.meta.glob<unknown>('../../../../../../contracts/fixtures/live_event/*.json', { import: 'default' }),
  ...import.meta.glob<unknown>('../fixtures/*.json', { import: 'default' }),
}

type Hello = Extract<LiveEvent, { type: 'hello' }>

export const DEFAULT_FIXTURE = 'bicep_curl_10reps'

export async function loadTimeline(name: string): Promise<LiveEvent[]> {
  const load = Object.entries(files).find(([path]) => path.endsWith(`/${name}.json`))?.[1]
  if (!load) throw new Error(`沒有範例時間軸 ${name}`)
  return ReplayTimeline.parse(await load())
}

export default {
  id: 'fixture',
  label: { en: 'Sample events (offline)', zh: '範例事件（不連網路）' },
  priority: 0,
  mockOnly: true,
  isSupported: () => true,
  create(opts) {
    const name = opts.params.get('fixture') || DEFAULT_FIXTURE
    const speed = Number(opts.params.get('speed')) > 0 ? Number(opts.params.get('speed')) : 1
    let timers: ReturnType<typeof setTimeout>[] = []
    let events: LiveEvent[] | null = null
    let onEvent: (event: FeedEvent) => void = () => {}
    let stopped = false
    let paused = false
    /** 下一則要送的是第幾則 */
    let next = 0
    let delivered = 0
    let reconnects = 0
    /** 目前的組數與次數（續接的 hello 要帶） */
    let set = 1
    let count = 0

    function deliver(e: LiveEvent) {
      if (e.type === 'hello' || e.type === 'rep_counted') {
        set = e.set
        count = e.count
      } else if (e.type === 'set_end' || e.type === 'set_discarded') {
        set = e.set + 1
        count = 0
      }
      delivered += 1
      onEvent(e)
    }

    /** 從第 next 則接著播：時間從上一則送出的那一刻算起 */
    function play() {
      if (!events) return
      const from = events[next - 1]?.t ?? 0
      timers = events.slice(next).map((e) =>
        setTimeout(() => {
          next += 1
          deliver(e)
        }, ((e.t - from) * 1000) / speed),
      )
    }

    function clear() {
      timers.forEach(clearTimeout)
      timers = []
    }

    return {
      start(_stream, handler) {
        onEvent = handler
        loadTimeline(name).then(
          (list) => {
            if (stopped) return
            events = list
            if (!paused) play()
          },
          (error: unknown) => {
            if (!stopped) onEvent({ type: 'link_failed', reason: String(error) })
          },
        )
      },
      suspend() {
        paused = true
        clear()
      },
      resume() {
        if (!paused || stopped) return
        paused = false
        reconnects += 1
        const hello = events?.find((e): e is Hello => e.type === 'hello')
        const last = events?.[next - 1]
        if (hello && last) deliver({ ...hello, seq: last.seq + 1, t: last.t, resumed: true, set, count })
        play()
      },
      stop() {
        stopped = true
        clear()
      },
      stats: () => ({ framesSent: 0, framesDropped: 0, fps: 0, reconnects, eventsReceived: delivered, frameSize: null }),
    }
  },
} satisfies TransportDef
