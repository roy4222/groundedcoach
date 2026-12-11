import { createContext, useContext, useSyncExternalStore } from 'react'
import { repAt } from './frames'

/**
 * 播放頭：整個分析畫面共用的「現在幾秒」。時間以影片為準：
 * 有影片時用 requestVideoFrameCallback 對時（沒有就退回 requestAnimationFrame 讀 currentTime）；
 * 沒影片時用內部時鐘跑骨架動畫。游標、階段亮燈、第幾下都讀這裡，不另外計時。
 */
export type PlayheadState = {
  t: number
  duration: number
  playing: boolean
  rate: number
  /** 目前是第幾下（session 的 reps[].rep） */
  rep: number | null
}

export type Playhead = PlayheadState & {
  seek: (t: number) => void
  selectRep: (n: number) => void
  play: () => void
  pause: () => void
  setRate: (rate: number) => void
}

export const RATES = [0.25, 0.5, 1] as const

type Rep = { rep: number; t_start: number; t_end: number }

/** 影片和播放頭差這麼多（秒）以內就當作同一個位置，不再跳。 */
const SYNC_EPS = 0.01

export type PlayheadStore = ReturnType<typeof createPlayhead>

/** start：一打開停的秒數（分析畫面給第一個計入的下開始的時間）；沒給是 0。 */
export function createPlayhead(opts: { duration: number; reps: readonly Rep[]; start?: number }) {
  const listeners = new Set<() => void>()
  const t0 = Math.min(Math.max(0, opts.start ?? 0), opts.duration)
  let state: PlayheadState = { t: t0, duration: opts.duration, playing: false, rate: 1, rep: repAt(opts.reps, t0)?.rep ?? null }
  let video: HTMLVideoElement | null = null
  let frameHandle = 0
  let rafHandle = 0
  let detach = () => {}

  const set = (patch: Partial<PlayheadState>) => {
    const next = { ...state, ...patch }
    if (patch.t !== undefined) next.rep = repAt(opts.reps, next.t)?.rep ?? null
    if (
      next.t === state.t && next.playing === state.playing && next.rate === state.rate &&
      next.duration === state.duration && next.rep === state.rep
    )
      return
    state = next
    for (const l of listeners) l()
  }
  const clamp = (t: number) => Math.min(Math.max(0, t), state.duration)

  /** 影片的時間：暫停時用 currentTime（就是拖到的位置）；播放時用這一幀真正顯示的時間。 */
  const syncFromVideo = (mediaTime?: number) => {
    if (!video) return
    // 還沒有中繼資料（剛接上，或換了來源被瀏覽器重設成 0 並發 timeupdate）：影片的時間還不算數，
    // 播放頭留在原位，等 loadedmetadata 再把影片對過來
    if (video.readyState === 0) return
    const t = !video.paused && mediaTime !== undefined ? mediaTime : video.currentTime
    set({ t, playing: !video.paused && !video.ended, rate: video.playbackRate })
  }

  // ---- 沒影片：內部時鐘 ----
  let last = 0
  const tick = (now: number) => {
    const dt = last ? (now - last) / 1000 : 0
    last = now
    const t = clamp(state.t + dt * state.rate)
    set({ t, playing: t < state.duration })
    rafHandle = state.playing ? requestAnimationFrame(tick) : 0
  }

  const store = {
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    getSnapshot: () => state,

    /** 接上影片元素（null＝拔掉，改用內部時鐘）。 */
    attachVideo(el: HTMLVideoElement | null) {
      const hadVideo = video !== null
      detach()
      video = el
      if (!el) {
        // 影片拔掉（例：播到一半解碼失敗、改播骨架）：不能停在「播放中」，長度回到序列的長度
        if (hadVideo) set({ playing: false, duration: opts.duration, t: Math.min(Math.max(0, state.t), opts.duration) })
        return
      }
      el.playbackRate = state.rate
      const onMeta = () => {
        if (Number.isFinite(el.duration) && el.duration > 0) set({ duration: el.duration })
        // 時間以播放頭為準：新接上（或換了來源）的影片跳到播放頭的位置，不從 0 開始。
        // 一打開就是第一個計入的下；換來源時接著原本的位置。已經在播的不硬拉。
        if (el.paused && Math.abs(el.currentTime - state.t) > SYNC_EPS) el.currentTime = clamp(state.t)
        syncFromVideo()
      }
      const onEvent = () => {
        syncFromVideo()
        if (!el.paused && !('requestVideoFrameCallback' in el)) loopRaf()
      }
      const loopRaf = () => {
        cancelAnimationFrame(rafHandle)
        const step = () => {
          syncFromVideo()
          rafHandle = video === el && !el.paused ? requestAnimationFrame(step) : 0
        }
        rafHandle = requestAnimationFrame(step)
      }
      const events = ['play', 'pause', 'seeked', 'ratechange', 'ended', 'timeupdate'] as const
      el.addEventListener('loadedmetadata', onMeta)
      for (const e of events) el.addEventListener(e, onEvent)
      if ('requestVideoFrameCallback' in el) {
        const onFrame: VideoFrameRequestCallback = (_now, meta) => {
          syncFromVideo(meta.mediaTime)
          frameHandle = el.requestVideoFrameCallback(onFrame)
        }
        frameHandle = el.requestVideoFrameCallback(onFrame)
      }
      if (el.readyState >= 1) onMeta()
      detach = () => {
        el.removeEventListener('loadedmetadata', onMeta)
        for (const e of events) el.removeEventListener(e, onEvent)
        if ('cancelVideoFrameCallback' in el) el.cancelVideoFrameCallback(frameHandle)
        cancelAnimationFrame(rafHandle)
        detach = () => {}
      }
    },

    seek(t: number) {
      const to = clamp(t)
      if (video) {
        video.currentTime = to
        set({ t: to })
      } else set({ t: to })
    },
    selectRep(n: number) {
      const r = opts.reps.find((x) => x.rep === n)
      if (r) store.seek(r.t_start)
    },
    play() {
      if (video) {
        if (video.ended || video.currentTime >= state.duration) video.currentTime = 0
        void video.play().catch(() => syncFromVideo())
        return
      }
      if (state.playing) return
      if (state.t >= state.duration) set({ t: 0 })
      last = 0
      set({ playing: true })
      rafHandle = requestAnimationFrame(tick)
    },
    pause() {
      if (video) video.pause()
      else {
        cancelAnimationFrame(rafHandle)
        set({ playing: false })
      }
    },
    setRate(rate: number) {
      if (video) video.playbackRate = rate
      set({ rate })
    },
    dispose() {
      detach()
      cancelAnimationFrame(rafHandle)
      listeners.clear()
    },
  }
  return store
}

export const PlayheadContext = createContext<PlayheadStore | null>(null)

/** `{t, duration, playing, rate, rep}` 加 `seek`、`selectRep`、`play`、`pause`、`setRate`。 */
export function usePlayhead(): Playhead {
  const store = useContext(PlayheadContext)
  if (!store) throw new Error('usePlayhead 要在分析畫面裡用（PlayheadContext）')
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot)
  return { ...state, seek: store.seek, selectRep: store.selectRep, play: store.play, pause: store.pause, setRate: store.setRate }
}
