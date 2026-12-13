import { cameraVerdict, MIME_CANDIDATES, orientationOf, pickMime, supportedMimes, toneWav, type TrackEvent } from './logic'

/**
 * 檢查頁（X17）的各項檢查。全部只在這支手機上跑，不上傳任何影像；結果由人複製貼回。
 * 每一項回 `{status, ...資料}`：ok＝跑完（資料裡可能寫著「被拒」「被打斷」）；
 * unsupported＝這個瀏覽器沒有這個 API；error＝檢查本身失敗（例如沒給相機權限）。
 */
export type ResultStatus = 'pending' | 'ok' | 'unsupported' | 'error'
export type Result = { status: ResultStatus } & Record<string, unknown>

export const CHECK_IDS = [
  'recorderFormats',
  'recording',
  'pick',
  'wakeLock',
  'videoFrameCallback',
  'audioVsCamera',
  'speechVsCamera',
  'peerConnection',
] as const
export type CheckId = (typeof CHECK_IDS)[number]

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))
const withTimeout = <T,>(p: Promise<T>, ms: number, fallback: T) => Promise.race([p, sleep(ms).then(() => fallback)])
const errText = (e: unknown) => (e instanceof Error ? `${e.name}: ${e.message}` : String(e))
const round = (n: number, digits = 0) => Number(n.toFixed(digits))

/** 跑一項；丟錯就記成 error，不讓其他項跟著停。 */
export async function guard(fn: () => Result | Promise<Result>): Promise<Result> {
  try {
    return await fn()
  } catch (e) {
    return { status: 'error', error: errText(e) }
  }
}

type UAData = { getHighEntropyValues(hints: string[]): Promise<Record<string, unknown>> }

/** 機型、系統、瀏覽器版本（Android Chrome 的 UA 字串藏了機型，要另外問 UA hints）。 */
export async function envInfo() {
  const uaData = (navigator as Navigator & { userAgentData?: UAData }).userAgentData
  const uaHints = await uaData
    ?.getHighEntropyValues(['model', 'platform', 'platformVersion', 'fullVersionList'])
    .catch(() => null)
  return {
    ranAt: new Date().toISOString(),
    userAgent: navigator.userAgent,
    uaHints: uaHints ?? null,
    screen: { width: screen.width, height: screen.height, dpr: devicePixelRatio },
    orientation: screen.orientation?.type ?? null,
    secureContext: isSecureContext,
  }
}
export type Env = Awaited<ReturnType<typeof envInfo>>

export function recorderFormats(): Result {
  if (typeof MediaRecorder === 'undefined') return { status: 'unsupported' }
  const supported = supportedMimes((t) => MediaRecorder.isTypeSupported(t))
  return { status: 'ok', supported, notSupported: MIME_CANDIDATES.filter((t) => !supported.includes(t)) }
}

export function peerConnection(): Result {
  if (typeof RTCPeerConnection === 'undefined') return { status: 'unsupported' }
  new RTCPeerConnection().close()
  const codecs = typeof RTCRtpSender === 'undefined' ? [] : (RTCRtpSender.getCapabilities?.('video')?.codecs ?? [])
  return { status: 'ok', videoCodecs: [...new Set(codecs.map((c) => c.mimeType))] }
}

/** 影片的長寬、方向、長度；解不開就回 decodable: false。 */
export async function videoMeta(blob: Blob): Promise<Record<string, unknown>> {
  const url = URL.createObjectURL(blob)
  const v = document.createElement('video')
  v.muted = true
  v.playsInline = true
  v.preload = 'metadata'
  try {
    const loaded = new Promise<boolean>((res) => {
      v.onloadedmetadata = () => res(true)
      v.onerror = () => res(false)
    })
    v.src = url
    v.load()
    if (!(await withTimeout(loaded, 8000, false))) return { decodable: false, mediaError: v.error?.code ?? 'timeout' }
    const { videoWidth: width, videoHeight: height, duration } = v
    return {
      decodable: true,
      width,
      height,
      orientation: orientationOf(width, height),
      durationS: Number.isFinite(duration) ? round(duration, 2) : null,
    }
  } finally {
    v.removeAttribute('src')
    URL.revokeObjectURL(url)
  }
}

/** 相簿選片：瀏覽器交出來的 file.type、副檔名、大小、解析度（不記檔名）。 */
export async function pickInfo(file: File): Promise<Result> {
  const ext = file.name.includes('.') ? (file.name.split('.').pop() ?? '').toLowerCase() : ''
  return { status: 'ok', type: file.type || '(empty)', extension: ext, bytes: file.size, ...(await videoMeta(file)) }
}

/** 一直數畫面：有 requestVideoFrameCallback 就數回呼，沒有就數 currentTime 變了幾次。 */
function frameCounter(video: HTMLVideoElement) {
  let frames = 0
  let stopped = false
  if (typeof video.requestVideoFrameCallback === 'function') {
    const tick = () => {
      if (stopped) return
      frames++
      video.requestVideoFrameCallback(tick)
    }
    video.requestVideoFrameCallback(tick)
  } else {
    let last = -1
    const tick = () => {
      if (stopped) return
      if (video.currentTime !== last) {
        last = video.currentTime
        frames++
      }
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  }
  return {
    read: () => frames,
    stop: () => void (stopped = true),
  }
}

async function countFrames(video: HTMLVideoElement, ms: number): Promise<number> {
  const c = frameCounter(video)
  await sleep(ms)
  c.stop()
  return c.read()
}

/** 只開相機、不收音（facingMode user：手機架著自拍）。 */
async function withCamera<T>(video: HTMLVideoElement, fn: (stream: MediaStream) => Promise<T>): Promise<T> {
  const stream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 720 } },
    audio: false,
  })
  try {
    video.srcObject = stream
    video.muted = true
    video.playsInline = true
    // 軌被靜音時（bug 218815）play() 可能永遠不回：最多等 5 秒，之後照樣量（量到 0 畫面就是答案）
    await withTimeout(video.play().catch(() => {}), 5000, undefined)
    return await fn(stream)
  } finally {
    stream.getTracks().forEach((t) => t.stop())
    video.srcObject = null
  }
}

function trackSettings(stream: MediaStream) {
  const s = stream.getVideoTracks()[0]?.getSettings() ?? {}
  return {
    width: s.width ?? null,
    height: s.height ?? null,
    frameRate: s.frameRate ? round(s.frameRate, 1) : null,
    facingMode: s.facingMode ?? null,
  }
}

async function frameCallbackCheck(video: HTMLVideoElement): Promise<Result> {
  if (!('requestVideoFrameCallback' in HTMLVideoElement.prototype)) return { status: 'unsupported' }
  return { status: 'ok', callbacksIn2s: await countFrames(video, 2000) }
}

/** 錄 5 秒：指定的格式、錄影器說的格式、實際產出的格式、大小、長寬方向。 */
async function recordingCheck(stream: MediaStream, ms = 5000): Promise<Result> {
  if (typeof MediaRecorder === 'undefined') return { status: 'unsupported' }
  const requested = pickMime((t) => MediaRecorder.isTypeSupported(t))
  const rec = new MediaRecorder(stream, requested ? { mimeType: requested } : undefined)
  const chunks: Blob[] = []
  rec.ondataavailable = (e) => void (e.data.size && chunks.push(e.data))
  const stopped = new Promise<void>((r) => (rec.onstop = () => r()))
  rec.start()
  await sleep(ms)
  rec.stop()
  await withTimeout(stopped, 5000, undefined)
  const blobType = chunks[0]?.type ?? ''
  const blob = new Blob(chunks, { type: blobType })
  return {
    status: 'ok',
    requested: requested || '(browser default)',
    recorderMimeType: rec.mimeType,
    blobType,
    seconds: ms / 1000,
    bytes: blob.size,
    camera: trackSettings(stream),
    ...(await videoMeta(blob)),
  }
}

/** 相機開著時做一件事（講話、播聲音），看相機軌有沒有被靜音、畫面有沒有停。 */
async function cameraDuring(
  video: HTMLVideoElement,
  stream: MediaStream,
  action: () => Promise<Record<string, unknown>>,
): Promise<Result> {
  const track = stream.getVideoTracks()[0]
  const t0 = performance.now()
  const events: TrackEvent[] = []
  const log = (type: string) => () => events.push({ type, atS: Number(((performance.now() - t0) / 1000).toFixed(1)) })
  const handlers = { mute: log('mute'), unmute: log('unmute'), ended: log('ended') }
  for (const [name, fn] of Object.entries(handlers)) track.addEventListener(name, fn)
  try {
    const framesBefore1s = await countFrames(video, 1000)
    const during = frameCounter(video)
    const start = performance.now()
    const outcome = await action()
    const duringMs = Math.round(performance.now() - start)
    during.stop()
    const framesAfter1s = await countFrames(video, 1000)
    const readyStateAfter = track.readyState
    return {
      status: 'ok',
      ...outcome,
      // 沒有 requestVideoFrameCallback 時只能數 currentTime 變了幾次：直播串流被凍住時它可能照走，數字不可靠
      frameSource: typeof video.requestVideoFrameCallback === 'function' ? 'requestVideoFrameCallback' : 'currentTime',
      framesBefore1s,
      framesDuring: during.read(),
      duringMs,
      framesAfter1s,
      mutedAfter: track.muted,
      readyStateAfter,
      events,
      cameraKeptRunning: cameraVerdict({ events, readyStateAfter, framesAfter1s }),
    }
  } finally {
    for (const [name, fn] of Object.entries(handlers)) track.removeEventListener(name, fn)
  }
}

async function speak(text: string): Promise<Record<string, unknown>> {
  const u = new SpeechSynthesisUtterance(text)
  u.lang = 'en-US'
  let started = false
  u.onstart = () => void (started = true)
  const speech = await withTimeout(
    new Promise<string>((res) => {
      u.onend = () => res('end')
      u.onerror = (e) => res(`error:${e.error}`)
      speechSynthesis.speak(u)
    }),
    10_000,
    'timeout',
  )
  if (speech === 'timeout') speechSynthesis.cancel()
  return { speech, speechStarted: started, voices: speechSynthesis.getVoices().length }
}

async function playTone(audio: HTMLAudioElement): Promise<Record<string, unknown>> {
  const url = URL.createObjectURL(new Blob([toneWav(1.5, 440)], { type: 'audio/wav' }))
  try {
    const ended = new Promise<string>((res) => {
      audio.onended = () => res('end')
      audio.onerror = () => res(`error:${audio.error?.code}`)
    })
    audio.src = url
    const played = await audio.play().then(
      () => 'playing',
      (e: unknown) => `error:${e instanceof Error ? e.name : e}`,
    )
    return { audio: played === 'playing' ? await withTimeout(ended, 5000, 'timeout') : played }
  } finally {
    audio.pause()
    URL.revokeObjectURL(url)
  }
}

let silentUrl = ''
/**
 * 一定要在點擊的當下（還沒 await 之前）呼叫：iOS 只讓「使用者點擊當下」開始播放聲音與語音，
 * 先各播一次靜音，之後的檢查才不會因為「不是點擊觸發」被擋，量到的才是相機的問題。
 */
export function unlockInGesture(audio: HTMLAudioElement): void {
  silentUrl ||= URL.createObjectURL(new Blob([toneWav(0.1, 0)], { type: 'audio/wav' }))
  audio.src = silentUrl
  audio.play().catch(() => {})
  if ('speechSynthesis' in window) speechSynthesis.speak(new SpeechSynthesisUtterance(' '))
}

export type WakeRequest = { result: Result; sentinel: WakeLockSentinel | null; grantedAt: number }

/**
 * 要在點擊的當下呼叫（不要先 await）。被拒（例如省電模式）不算檢查失敗，記成 granted: false。
 * sentinel 交給畫面自己管：重跑、離開頁面時放掉，也由畫面聽 release。
 */
export async function requestWakeLock(): Promise<WakeRequest> {
  if (!('wakeLock' in navigator)) return { result: { status: 'unsupported' }, sentinel: null, grantedAt: 0 }
  try {
    const sentinel = await navigator.wakeLock.request('screen')
    return { result: { status: 'ok', granted: true }, sentinel, grantedAt: Date.now() }
  } catch (e) {
    return { result: { status: 'ok', granted: false, error: errText(e) }, sentinel: null, grantedAt: 0 }
  }
}

/**
 * 依序跑要相機的那幾項；每段各開一次相機，前一段被打斷不會拖累後一段。
 * 語音放最後（WebKit bug 218815：講話後相機軌被靜音、不會自己恢復）；被打斷時再試「重開相機救不救得回來」。
 * signal 中止（離開頁面）後不再開相機。
 */
export async function runCameraChecks(
  video: HTMLVideoElement,
  audio: HTMLAudioElement,
  set: (id: CheckId, r: Result) => void,
  signal: AbortSignal,
): Promise<void> {
  if (!navigator.mediaDevices?.getUserMedia) {
    const r: Result = { status: 'unsupported', reason: 'no navigator.mediaDevices.getUserMedia (needs HTTPS)' }
    for (const id of ['videoFrameCallback', 'recording', 'audioVsCamera', 'speechVsCamera'] as const) set(id, r)
    return
  }
  if (signal.aborted) return
  const first = await guard(() =>
    withCamera(video, async (stream) => {
      set('videoFrameCallback', await guard(() => frameCallbackCheck(video)))
      set('recording', await guard(() => recordingCheck(stream)))
      return { status: 'ok' }
    }),
  )
  if (first.status === 'error') {
    set('videoFrameCallback', first)
    set('recording', first)
  }

  if (signal.aborted) return
  set('audioVsCamera', await guard(() => withCamera(video, (s) => cameraDuring(video, s, () => playTone(audio)))))

  if (!('speechSynthesis' in window)) return set('speechVsCamera', { status: 'unsupported' })
  if (signal.aborted) return
  const speech = await guard(() =>
    withCamera(video, (s) => cameraDuring(video, s, () => speak('Keep your elbows close to your body.'))),
  )
  if (speech.cameraKeptRunning === false && !signal.aborted)
    speech.reopenFramesIn1s = await withCamera(video, () => countFrames(video, 1000)).catch(errText)
  set('speechVsCamera', speech)
}
