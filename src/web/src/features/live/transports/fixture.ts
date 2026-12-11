import { TimelineSchema, type Timeline } from '../protocol'
import type { TransportDef } from './index'

/**
 * 假傳輸：在瀏覽器裡照時間重播範例事件，不連網路、不送影像（mock 模式預設用它）。
 * 網址查詢字串：`fixture=<fixtures/ 底下的檔名>`（預設 ten_reps）、`speed=<倍速>`（預設 1）。
 */
const files = import.meta.glob<unknown>('../fixtures/*.json', { import: 'default' })

export const DEFAULT_FIXTURE = 'ten_reps'

export async function loadTimeline(name: string): Promise<Timeline> {
  const load = files[`../fixtures/${name}.json`]
  if (!load) throw new Error(`沒有範例時間軸 ${name}`)
  return TimelineSchema.parse(await load())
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
    const timers: ReturnType<typeof setTimeout>[] = []
    let stopped = false
    let delivered = 0
    return {
      start(_stream, onEvent) {
        loadTimeline(name).then(
          (timeline) => {
            if (stopped) return
            for (const { at_ms, event } of timeline.events)
              timers.push(
                setTimeout(() => {
                  delivered += 1
                  onEvent(event)
                }, at_ms / speed),
              )
          },
          (error: unknown) => {
            if (!stopped) onEvent({ type: 'error', code: 'fixture', message: String(error) })
          },
        )
      },
      stop() {
        stopped = true
        timers.forEach(clearTimeout)
      },
      stats: () => ({ framesSent: 0, framesDropped: 0, fps: 0, reconnects: 0, eventsReceived: delivered, frameSize: null }),
    }
  },
} satisfies TransportDef
