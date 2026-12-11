import { Volume2, VolumeX } from 'lucide-react'
import { useEffect, useReducer, useState } from 'react'
import { pick, useStrings, type Lang } from '@/lib/i18n'
import { getSetting } from '@/lib/settings'
import type { LiveCamera } from '../plugins'
import type { FeedEvent } from '../protocol'
import { MAX_CUES_PER_SET, type LiveSnapshot } from '../useLiveSession'
import type { CueProps } from './index'
import strings from './voice.strings'

/**
 * 即時模式的語音提示（D8d1 的 cues 外掛點）：唸次數、重大錯誤（一組最多 3 則）、一組結束。用瀏覽器內建的語音合成。
 *
 * iOS 上呼叫語音可能讓相機軌被靜音、不再恢復（WebKit 218815）。所以（PM 12/11 定）：
 * - 預設關。X17 實測表（ROY-625）還沒有「相機開著時呼叫語音」的結果，測到前一律要使用者自己點開。
 * - 第一次發聲要在使用者點擊裡（瀏覽器規定）：點開關、或之後在畫面上點任何地方解鎖。
 * - 從開始講到講完後 WATCH_MS 內相機軌被靜音，就停用語音、記住這台、請頁面重開相機；文字提示（cues/text）照常顯示。
 */
export const WATCH_MS = 2000
/** 講話時一直盯著；瀏覽器漏發 end 事件時，最多盯這麼久。 */
const MAX_UTTERANCE_MS = 15_000

const PREF_KEY = 'gc.live.voice'
const BLOCKED_KEY = 'gc.live.voiceBlocked'
const VOICE_LANG: Record<Lang, string> = { en: 'en-US', zh: 'zh-TW' }

type KeyStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>
export type VoiceDeps = {
  synth?: Pick<SpeechSynthesis, 'speak' | 'cancel' | 'speaking' | 'pending'> | null
  Utterance?: typeof SpeechSynthesisUtterance | null
  lang?: () => Lang
  storage?: KeyStore | null
}

function browserStorage(): KeyStore | null {
  try {
    return globalThis.localStorage ?? null
  } catch {
    return null
  }
}

/** 頁面沒給相機時：不盯、不重開。 */
const NO_CAMERA: Pick<LiveCamera, 'track' | 'restart'> = { track: () => null, restart: () => Promise.resolve() }

export class VoiceCoach {
  enabled: boolean
  /** 這台曾因語音讓相機中斷（記在瀏覽器裡）。 */
  blocked: boolean
  readonly supported: boolean
  private unlocked = false
  private spoke = false
  private lastKind: 'count' | 'other' = 'other'
  /** 還沒講完的提示、一組結束：有的話不取消（cancel 會清掉整個佇列，提示會被切掉） */
  private pendingOthers = new Set<object>()
  private setNo = 0
  private cuesThisSet = 0
  private lastCount = 0
  private listeners = new Set<(reason: 'change' | 'trip') => void>()
  private synth: VoiceDeps['synth']
  private Utterance: VoiceDeps['Utterance']
  private lang: () => Lang
  private storage: KeyStore | null
  private stopWatch: (() => void) | null = null
  private camera: Pick<LiveCamera, 'track' | 'restart'>

  constructor(camera: Pick<LiveCamera, 'track' | 'restart'> | undefined, deps: VoiceDeps = {}) {
    this.camera = camera ?? NO_CAMERA
    this.synth = deps.synth !== undefined ? deps.synth : (globalThis.speechSynthesis ?? null)
    this.Utterance = deps.Utterance !== undefined ? deps.Utterance : (globalThis.SpeechSynthesisUtterance ?? null)
    this.lang = deps.lang ?? (() => getSetting('lang'))
    this.storage = deps.storage !== undefined ? deps.storage : browserStorage()
    this.supported = Boolean(this.synth && this.Utterance)
    this.blocked = this.read(BLOCKED_KEY) === '1'
    this.enabled = this.supported && this.read(PREF_KEY) === 'on'
  }

  get text() {
    return pick(strings, this.lang())
  }

  /** 頁面換了相機物件時呼叫；沒給相機就不盯、不重開。 */
  setCamera(camera: Pick<LiveCamera, 'track' | 'restart'> | undefined) {
    this.camera = camera ?? NO_CAMERA
  }

  /** 使用者點開關時呼叫（要在點擊的處理函式裡，才能解鎖語音）。 */
  setEnabled(on: boolean) {
    if (on && !this.supported) return
    this.enabled = on
    this.write(PREF_KEY, on ? 'on' : 'off')
    if (on) {
      this.blocked = false
      this.storage?.removeItem(BLOCKED_KEY)
      this.unlock()
    } else {
      this.silence()
    }
    this.notify()
  }

  /** 使用者在畫面上點了一下：開著就唸一句確認，順便解鎖語音。 */
  unlock() {
    if (!this.enabled || this.unlocked) return
    this.unlocked = true
    this.say(this.text.spokenOn)
  }

  /** 換到第幾組（頁面的 snapshot.setNo）：錯誤提示的則數從 0 算。 */
  beginSet(setNo: number) {
    if (setNo === this.setNo) return
    this.setNo = setNo
    this.cuesThisSet = 0
    this.lastCount = 0
  }

  onEvent(e: FeedEvent) {
    switch (e.type) {
      case 'rep_counted':
        this.lastCount = e.count
        this.say(String(e.count), 'count')
        break
      case 'cue':
        // 狀態機已經擋掉超過上限的提示；這裡再守一次（語音最煩人）
        if (++this.cuesThisSet <= MAX_CUES_PER_SET) this.say(e.text[this.lang()])
        break
      case 'set_end':
        this.say(this.text.setDone.replace('{count}', String(this.lastCount)))
        break
    }
  }

  /** 狀態變了就通知；reason 是 trip＝剛因為相機被靜音停用語音。 */
  onChange(listener: (reason: 'change' | 'trip') => void): () => void {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }

  dispose() {
    this.silence()
  }

  private say(text: string, kind: 'count' | 'other' = 'other') {
    if (!this.enabled || !this.unlocked || !this.synth || !this.Utterance) return
    // 動作比語音快時，舊的次數還在排隊就丟掉，只唸最新的；提示還沒講完就不丟（不然會一起被切掉）
    const busy = this.synth.speaking || this.synth.pending
    if (kind === 'count' && this.lastKind === 'count' && this.pendingOthers.size === 0 && busy) this.synth.cancel()
    this.lastKind = kind
    const u = new this.Utterance(text)
    u.lang = VOICE_LANG[this.lang()]
    u.rate = 1.1
    if (kind === 'other') this.pendingOthers.add(u)
    const ended = () => {
      this.pendingOthers.delete(u)
      this.watch(WATCH_MS) // 講完後再盯 WATCH_MS
    }
    u.onstart = () => this.watch()
    u.onend = ended
    u.onerror = ended
    this.spoke = true
    this.synth.speak(u)
    this.watch()
  }

  /**
   * 盯著相機軌：講話時一直盯、講完後再盯 `ms`（WATCH_MS）；這段時間被靜音就是語音害的（WebKit 218815）。
   * 每次呼叫取代上一次（連續講話就一直延長）。
   */
  private watch(ms = MAX_UTTERANCE_MS) {
    if (!this.enabled) return
    const track = this.camera.track()
    if (!track || track.readyState === 'ended' || track.muted) return
    this.stopWatch?.()
    // 只看「靜音」：軌道結束多半是頁面自己停掉或換鏡頭；切到背景時 iOS 也會靜音，不算語音害的
    const blame = () => {
      const hidden = typeof document !== 'undefined' && document.hidden
      if (!hidden && this.camera.track() === track && track.readyState === 'live') this.trip()
    }
    const timer = setTimeout(() => {
      this.stopWatch?.()
      if (track.muted) blame() // 事件漏掉時的保險
    }, ms)
    track.addEventListener('mute', blame)
    this.stopWatch = () => {
      clearTimeout(timer)
      track.removeEventListener('mute', blame)
      this.stopWatch = null
    }
  }

  private trip() {
    if (this.blocked && !this.enabled) return
    this.enabled = false
    this.blocked = true
    this.write(PREF_KEY, 'off')
    this.write(BLOCKED_KEY, '1')
    this.silence()
    this.notify('trip')
    this.camera.restart().catch((err: unknown) => console.error('[voice] 重開相機失敗', err))
  }

  private silence() {
    this.stopWatch?.()
    this.pendingOthers.clear()
    if (this.spoke) this.synth?.cancel()
  }

  private notify(reason: 'change' | 'trip' = 'change') {
    for (const l of [...this.listeners]) l(reason)
  }

  private read(key: string) {
    try {
      return this.storage?.getItem(key) ?? null
    } catch {
      return null
    }
  }

  private write(key: string, value: string) {
    try {
      this.storage?.setItem(key, value)
    } catch {
      // 存不了就只在這一頁有效
    }
  }
}

/** 進行中只在停用後顯示這麼久的原因（不一直蓋著大字次數）；沒在進行中就一直顯示。 */
export const NOTE_MS = 6000
const RUNNING: LiveSnapshot['state'][] = ['connecting', 'live', 'reconnecting']

/** 語音開關（右上角，疊圖開關的左邊）與停用原因。 */
export default function VoiceCue({ feed, snapshot, camera }: CueProps) {
  const t = useStrings(strings)
  const [coach] = useState(() => new VoiceCoach(camera))
  const [, rerender] = useReducer((n: number) => n + 1, 0)
  const [recentTrip, setRecentTrip] = useState(false)

  useEffect(() => coach.setCamera(camera), [coach, camera])
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined
    const off = coach.onChange((reason) => {
      rerender()
      if (reason !== 'trip') return
      setRecentTrip(true)
      clearTimeout(timer)
      timer = setTimeout(() => setRecentTrip(false), NOTE_MS)
    })
    return () => {
      off()
      clearTimeout(timer)
    }
  }, [coach])
  useEffect(() => feed.subscribe((e) => coach.onEvent(e)), [feed, coach])
  useEffect(() => coach.beginSet(snapshot.setNo), [coach, snapshot.setNo])
  useEffect(() => {
    // 記得開過時，等使用者在畫面上點任何地方（例如「開始」）才解鎖；click 在手機上才算使用者動作
    const onTap = (e: MouseEvent) => {
      // 點語音開關本身不算（要關掉時不該先講一句）
      if (e.target instanceof Element && e.target.closest('[data-voice-toggle]')) return
      coach.unlock()
    }
    document.addEventListener('click', onTap, true)
    return () => {
      document.removeEventListener('click', onTap, true)
      coach.dispose()
    }
  }, [coach])

  // 名稱固定、開關狀態看 aria-pressed（報讀才不會「語音關、未按下」雙重否定）；滑過去的提示寫目前狀態
  const label = coach.supported ? t.label : t.unsupported
  const stateText = !coach.supported ? t.unsupported : coach.enabled ? t.toggleOn : t.toggleOff
  const Icon = coach.enabled ? Volume2 : VolumeX
  const showNote = coach.blocked && (recentTrip || !RUNNING.includes(snapshot.state))
  return (
    <>
      {/* 固定大小的圖示鈕，排在疊圖開關（右上角）的左邊 */}
      <button
        type="button"
        data-voice-toggle
        aria-pressed={coach.enabled}
        aria-label={label}
        title={stateText}
        disabled={!coach.supported}
        onClick={() => coach.setEnabled(!coach.enabled)}
        className={`absolute right-[calc(var(--gc-space-2)*2_+_var(--gc-tap))] top-(--gc-space-2) grid size-(--gc-tap) place-items-center rounded-full border border-(--gc-border) disabled:opacity-50 ${coach.enabled ? 'bg-(--gc-accent) text-(--gc-accent-fg)' : 'bg-(--gc-surface) text-(--gc-fg)'}`}
      >
        <Icon aria-hidden className="size-5" />
      </button>
      {showNote && (
        // 排在疊圖的「示意」那一行（1.5rem）底下
        <p
          role="status"
          className="pointer-events-none absolute right-(--gc-space-2) top-[calc(var(--gc-space-2)_+_var(--gc-tap)_+_var(--gc-space-1)*2_+_1.5rem)] max-w-[14rem] rounded-(--gc-radius) bg-(--gc-status-fix-bg) p-(--gc-space-2) text-(length:--gc-text-xs) text-(--gc-status-fix)"
        >
          {t.blocked}
        </p>
      )}
    </>
  )
}
