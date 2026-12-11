import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { FeedEvent } from './protocol'
import type { LiveTransport, TransportStats } from './transports'

/**
 * 即時一組的狀態機（ROY-632 票面的圖）：
 *   idle → connecting（開始）→ live（收到 hello）→ ended（set_end 或按停止）
 *   live → reconnecting（斷線、切到背景）→ live（重連後收到 hello）；reconnecting 超過 10 秒 → ended
 * `step` 是純函式（好測）；`createLiveSession` 把傳輸接上狀態機；`useLiveSession` 給畫面用。
 */
export type LiveState = 'idle' | 'connecting' | 'live' | 'reconnecting' | 'ended'
export type EndReason = 'set_end' | 'stopped' | 'lost' | 'closed' | 'discarded' | 'error'

/** 一組最多顯示幾則重大錯誤提示。後端也限 3 則；前端另外守一次。 */
export const MAX_CUES_PER_SET = 3
/** 重連超過這麼久就結束這一組。 */
export const RECONNECT_LIMIT_MS = 10_000

export type LiveSnapshot = {
  state: LiveState
  /** 第幾組（每按一次開始加 1）；cues／overlays 用它知道換組了 */
  setNo: number
  count: number
  /** 這一組已經交給 cues 的提示則數（≤ MAX_CUES_PER_SET） */
  cuesShown: number
  /** 超過上限、丟掉的提示則數 */
  cuesDropped: number
  liveId: string | null
  sessionId: string | null
  endReason: EndReason | null
  errorMessage: string | null
  reconnectingSince: number | null
  serverStats: { framesReceived: number; framesDropped: number } | null
}

export const INITIAL_SNAPSHOT: Readonly<LiveSnapshot> = Object.freeze({
  state: 'idle',
  setNo: 0,
  count: 0,
  cuesShown: 0,
  cuesDropped: 0,
  liveId: null,
  sessionId: null,
  endReason: null,
  errorMessage: null,
  reconnectingSince: null,
  serverStats: null,
})

export type SessionInput =
  | { type: 'start'; at: number }
  | { type: 'stop'; at: number }
  /** 切到背景：手機停送影像，回前景要重連 */
  | { type: 'suspend'; at: number }
  | { type: 'tick'; at: number }
  | { type: 'event'; event: FeedEvent; at: number }

/** 走一步狀態機。`forward`：這個事件要不要交給 cues／overlays（超過上限的提示不交）。 */
export function step(s: LiveSnapshot, input: SessionInput): { next: LiveSnapshot; forward: boolean } {
  const same = { next: s, forward: false }
  const running = s.state === 'connecting' || s.state === 'live' || s.state === 'reconnecting'
  const end = (reason: EndReason, extra: Partial<LiveSnapshot> = {}) => ({
    next: { ...s, state: 'ended' as const, endReason: reason, reconnectingSince: null, ...extra },
    forward: true,
  })
  const lose = (at: number) => ({
    next: { ...s, state: 'reconnecting' as const, reconnectingSince: s.reconnectingSince ?? at },
    forward: true,
  })

  switch (input.type) {
    case 'start':
      if (running) return same
      return { next: { ...INITIAL_SNAPSHOT, state: 'connecting', setNo: s.setNo + 1 }, forward: false }
    case 'stop':
      return running ? end('stopped') : same
    case 'suspend':
      return s.state === 'connecting' || s.state === 'live' ? lose(input.at) : same
    case 'tick':
      return s.state === 'reconnecting' && s.reconnectingSince !== null && input.at - s.reconnectingSince > RECONNECT_LIMIT_MS
        ? end('lost')
        : same
    case 'event':
      break
  }

  const e = input.event
  if (!running) return same

  switch (e.type) {
    case 'hello':
      return { next: { ...s, state: 'live', liveId: e.live_id, reconnectingSince: null }, forward: true }
    case 'link_lost':
      return lose(input.at)
    case 'rep_counted':
      return { next: { ...s, count: e.count }, forward: true }
    case 'cue':
      if (s.cuesShown >= MAX_CUES_PER_SET) return { next: { ...s, cuesDropped: s.cuesDropped + 1 }, forward: false }
      return { next: { ...s, cuesShown: s.cuesShown + 1 }, forward: true }
    case 'stats':
      return {
        next: { ...s, serverStats: { framesReceived: e.frames_received, framesDropped: e.frames_dropped } },
        forward: true,
      }
    case 'set_end':
      return end('set_end', { sessionId: e.session_id })
    case 'set_discarded':
      return end('discarded')
    case 'closed':
      return end('closed')
    case 'error':
      return end('error', { errorMessage: e.message })
    case 'keypoints':
    case 'stalled':
    case 'report_ready':
      return { next: s, forward: true }
  }
}

/** cues／overlays 訂閱這一組的事件（訂閱之後才收到的；超過上限的提示不會來）。 */
export type LiveFeed = { subscribe(listener: (event: FeedEvent) => void): () => void }

export type LiveSession = {
  getSnapshot(): LiveSnapshot
  subscribe(listener: () => void): () => void
  feed: LiveFeed
  /** 開始一組：每組用 createTransport 開一個新的傳輸（建立失敗就以 error 結束這一組） */
  start(stream: MediaStream, createTransport: () => LiveTransport): void
  stop(): void
  /** 切到背景：停掉傳輸，進 reconnecting */
  suspend(): void
  /** 切到背景停掉了傳輸、還在等回前景 */
  needsResume(): boolean
  /** 回前景：開新的傳輸（後端送 hello 就回到 live）；背景超過 10 秒就直接結束 */
  resume(stream: MediaStream): void
  /** 這一組的連線數字；切背景換了傳輸也接著累加（回前景重連算一次重連） */
  stats(): TransportStats | null
}

function addStats(a: TransportStats | null, b: TransportStats): TransportStats {
  if (!a) return b
  return {
    framesSent: a.framesSent + b.framesSent,
    framesDropped: a.framesDropped + b.framesDropped,
    reconnects: a.reconnects + b.reconnects,
    eventsReceived: a.eventsReceived + b.eventsReceived,
    fps: b.fps,
    frameSize: b.frameSize ?? a.frameSize,
  }
}

/** 一頁一個 session，一組一組接著做：setNo 每按一次開始加 1。 */
export function createLiveSession(opts: { now?: () => number; tickMs?: number } = {}): LiveSession {
  const now = opts.now ?? (() => performance.now())
  let snapshot: LiveSnapshot = INITIAL_SNAPSHOT
  let transport: LiveTransport | null = null
  let createTransport: (() => LiveTransport) | null = null
  /** 這一組已經關掉的傳輸的數字 */
  let carried: TransportStats | null = null
  let ticker: ReturnType<typeof setInterval> | null = null
  const listeners = new Set<() => void>()
  const feedListeners = new Set<(event: FeedEvent) => void>()

  function closeTransport() {
    if (!transport) return
    carried = addStats(carried, transport.stats())
    transport.stop()
    transport = null
  }

  function apply(input: SessionInput) {
    const { next, forward } = step(snapshot, input)
    const changed = next !== snapshot
    snapshot = next
    if (snapshot.state === 'ended') {
      closeTransport()
      if (ticker) clearInterval(ticker)
      ticker = null
    }
    if (changed) for (const l of [...listeners]) l()
    if (forward && input.type === 'event') for (const l of [...feedListeners]) l(input.event)
  }

  function openTransport(stream: MediaStream) {
    try {
      const t = createTransport!()
      transport = t
      t.start(stream, (event) => {
        if (transport === t) apply({ type: 'event', event, at: now() })
      })
    } catch (error) {
      transport = null
      apply({ type: 'event', event: { type: 'error', code: 'transport', message: String(error) }, at: now() })
    }
  }

  const needsResume = () => snapshot.state === 'reconnecting' && transport === null

  return {
    getSnapshot: () => snapshot,
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    feed: {
      subscribe(listener) {
        feedListeners.add(listener)
        return () => feedListeners.delete(listener)
      },
    },
    start(stream, factory) {
      if (snapshot.state !== 'idle' && snapshot.state !== 'ended') return
      createTransport = factory
      carried = null
      apply({ type: 'start', at: now() })
      ticker = setInterval(() => apply({ type: 'tick', at: now() }), opts.tickMs ?? 500)
      openTransport(stream)
    },
    stop() {
      apply({ type: 'stop', at: now() })
    },
    suspend() {
      if (snapshot.state !== 'connecting' && snapshot.state !== 'live' && snapshot.state !== 'reconnecting') return
      closeTransport()
      apply({ type: 'suspend', at: now() })
    },
    needsResume,
    resume(stream) {
      if (!needsResume()) return
      apply({ type: 'tick', at: now() }) // 背景太久（計時器在背景會停）就直接結束
      if (snapshot.state !== 'reconnecting') return
      if (carried) carried = { ...carried, reconnects: carried.reconnects + 1 }
      openTransport(stream)
    },
    stats() {
      const current = transport?.stats() ?? null
      return current ? addStats(carried, current) : carried
    },
  }
}

/**
 * 畫面用：一頁一個 session。切到背景時停送影像、進 reconnecting；回前景時重連
 * （相機軌道沒了就呼叫 reopen 重開；重開好時已經不需要了就馬上關掉，不讓相機一直開著）。
 */
export function useLiveSession() {
  const [session] = useState(() => createLiveSession())
  const snapshot = useSyncExternalStore(session.subscribe, session.getSnapshot)
  const streamRef = useRef<MediaStream | null>(null)
  const reopenRef = useRef<(() => Promise<MediaStream>) | null>(null)
  /** restartCamera 正在重開相機（回前景時不要同時再接回一次） */
  const restarting = useRef<Promise<void> | null>(null)

  const start = useCallback(
    (stream: MediaStream, createTransport: () => LiveTransport, reopen: () => Promise<MediaStream>) => {
      streamRef.current = stream
      reopenRef.current = reopen
      session.start(stream, createTransport)
    },
    [session],
  )

  useEffect(() => {
    const hidden = () => document.visibilityState === 'hidden'
    const onVisibility = async () => {
      if (hidden()) return session.suspend()
      if (!session.needsResume() || restarting.current) return
      let stream = streamRef.current
      if (!stream || stream.getVideoTracks().every((t) => t.readyState === 'ended')) {
        stream = (await reopenRef.current?.().catch(() => null)) ?? null
        if (!stream) return
        if (!session.needsResume() || hidden()) {
          stream.getTracks().forEach((t) => t.stop())
          return
        }
        streamRef.current = stream
      }
      session.resume(stream)
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      document.removeEventListener('visibilitychange', onVisibility)
      session.stop()
    }
  }, [session])

  /**
   * 重開相機並接回這一組（ROY-655：語音讓相機軌被靜音時用）：停掉傳輸、重開相機、開新的傳輸，
   * 跟切背景回來一樣（算一次重連）。沒在進行中就不做事；重開好時已經不需要了（結束、切到背景）就關掉新的，
   * 回前景時照原本的流程再開。同時只跑一次。重開失敗就丟錯（頁面顯示相機錯誤）。
   */
  const restartCamera = useCallback(() => {
    restarting.current ??= (async () => {
      const reopen = reopenRef.current
      if (!reopen) return
      session.suspend()
      if (!session.needsResume()) return
      const stream = await reopen()
      if (!session.needsResume() || document.visibilityState === 'hidden') {
        stream.getTracks().forEach((t) => t.stop())
        return
      }
      streamRef.current = stream
      session.resume(stream)
    })().finally(() => {
      restarting.current = null
    })
    return restarting.current
  }, [session])

  return { snapshot, feed: session.feed, start, stop: session.stop, stats: session.stats, restartCamera }
}
