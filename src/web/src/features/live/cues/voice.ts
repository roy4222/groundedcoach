import { MAX_CUES_PER_SET, type LiveEvent } from '@contracts/live'
import { pick, type Lang } from '@/lib/i18n'
import { getSetting, subscribe } from '@/lib/settings'
import strings from './voice.strings'

/**
 * 即時模式的語音提示（D8d1 的 cues 外掛點）：唸次數、重大錯誤（一組最多 3 則）、一組結束。用瀏覽器內建的語音合成。
 *
 * iOS 上呼叫語音可能讓相機軌被靜音、不再恢復（WebKit 218815）。所以：
 * - 預設關。X17 實測表（ROY-625）還沒有「相機開著時呼叫語音」的結果，測到前一律要使用者自己點開。
 * - 第一次發聲要在使用者點擊裡（瀏覽器規定）：點開關、或之後在畫面上點任何地方解鎖。
 * - 每次講話後 WATCH_MS 內相機軌被靜音或結束，就停用語音、記住這台、請畫面重開相機；文字提示（cues/text）照常顯示。
 */
export const WATCH_MS = 2000

const PREF_KEY = 'gc.live.voice'
const BLOCKED_KEY = 'gc.live.voiceBlocked'
const VOICE_LANG: Record<Lang, string> = { en: 'en-US', zh: 'zh-TW' }

/** D8d1 cues 外掛點給的能力。D8d1 合併前照票面先定，合併後改 import 它的型別。 */
export type CueContext = {
  /** 目前的相機影像軌；重開相機後會換一條。 */
  videoTrack(): MediaStreamTrack | null
  restartCamera(): void | Promise<void>
}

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

export class VoiceCoach {
  enabled: boolean
  /** 這台曾因語音讓相機中斷（記在瀏覽器裡）。 */
  blocked: boolean
  readonly supported: boolean
  private unlocked = false
  private spoke = false
  private lastKind: 'count' | 'other' = 'other'
  private cuesBySet = new Map<number, number>()
  private listeners = new Set<() => void>()
  private synth: VoiceDeps['synth']
  private Utterance: VoiceDeps['Utterance']
  private lang: () => Lang
  private storage: KeyStore | null
  private stopWatch: (() => void) | null = null
  private ctx: CueContext

  constructor(ctx: CueContext, deps: VoiceDeps = {}) {
    this.ctx = ctx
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

  onEvent(e: LiveEvent) {
    switch (e.type) {
      case 'rep_counted':
        this.say(String(e.count), 'count')
        break
      case 'cue': {
        const n = (this.cuesBySet.get(e.set) ?? 0) + 1
        this.cuesBySet.set(e.set, n)
        if (n <= MAX_CUES_PER_SET) this.say(e.text[this.lang()])
        break
      }
      case 'set_end':
        this.say(this.text.setDone.replace('{count}', String(e.count)))
        this.cuesBySet.delete(e.set)
        break
      case 'set_discarded':
        this.cuesBySet.delete(e.set)
        break
    }
  }

  onChange(listener: () => void): () => void {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }

  dispose() {
    this.silence()
    this.listeners.clear()
  }

  private say(text: string, kind: 'count' | 'other' = 'other') {
    if (!this.enabled || !this.unlocked || !this.synth || !this.Utterance) return
    // 動作比語音快時，舊的次數還在排隊就丟掉，只唸最新的
    if (kind === 'count' && this.lastKind === 'count' && (this.synth.speaking || this.synth.pending)) this.synth.cancel()
    this.lastKind = kind
    const u = new this.Utterance(text)
    u.lang = VOICE_LANG[this.lang()]
    u.rate = 1.1
    u.onstart = () => this.watch()
    this.spoke = true
    this.synth.speak(u)
    this.watch()
  }

  /** 講話後盯著相機軌 WATCH_MS：被靜音或結束就是語音害的（WebKit 218815）。重複講話會延長。 */
  private watch() {
    const track = this.ctx.videoTrack()
    if (!track || track.readyState === 'ended' || track.muted) return
    this.stopWatch?.()
    // 只看「靜音」：軌道結束多半是畫面自己停掉或換鏡頭；切到背景時 iOS 也會靜音，不算語音害的
    const blame = () => {
      const hidden = typeof document !== 'undefined' && document.hidden
      if (!hidden && this.ctx.videoTrack() === track && track.readyState === 'live') this.trip()
    }
    const timer = setTimeout(() => {
      this.stopWatch?.()
      if (track.muted) blame() // 事件漏掉時的保險
    }, WATCH_MS)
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
    this.notify()
    new Promise<void>((resolve) => resolve(this.ctx.restartCamera())).catch((err) =>
      console.error('[voice] 重開相機失敗', err),
    )
  }

  private silence() {
    this.stopWatch?.()
    if (this.spoke) this.synth?.cancel()
  }

  private notify() {
    for (const l of [...this.listeners]) l()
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

/** cues 外掛點的預設匯出：D8d1 自動載入，開始即時時 create、結束時 dispose。 */
const voice = {
  id: 'voice',
  create(ctx: CueContext & { root?: HTMLElement }) {
    const coach = new VoiceCoach(ctx)
    const unmount = mountToggle(coach, ctx.root)
    return {
      onEvent: (e: LiveEvent) => coach.onEvent(e),
      dispose: () => {
        unmount()
        coach.dispose()
      },
    }
  },
}
export default voice

/** 開關按鈕與停用原因。外掛點只給事件、不給 React 的位置，所以直接放 DOM。 */
function mountToggle(coach: VoiceCoach, root?: HTMLElement): () => void {
  if (typeof document === 'undefined') return () => {}
  const box = document.createElement('div')
  box.dataset.gcCue = 'voice'
  box.className = 'fixed bottom-[calc(var(--gc-nav-height)+var(--gc-space-3))] left-(--gc-space-3) z-50 flex max-w-[70vw] flex-col gap-(--gc-space-1)'
  const button = document.createElement('button')
  button.type = 'button'
  button.className =
    'min-h-(--gc-tap) self-start rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-3) text-(length:--gc-text-sm) text-(--gc-fg)'
  const note = document.createElement('p')
  note.setAttribute('role', 'status')
  note.className = 'rounded-(--gc-radius) bg-(--gc-status-fix-bg) p-(--gc-space-2) text-(length:--gc-text-xs) text-(--gc-status-fix)'
  box.append(button, note)
  ;(root ?? document.body).append(box)

  const render = () => {
    const t = coach.text
    button.disabled = !coach.supported
    button.setAttribute('aria-pressed', String(coach.enabled))
    button.textContent = !coach.supported ? t.unsupported : coach.enabled ? t.toggleOn : t.toggleOff
    note.textContent = coach.blocked ? t.blocked : ''
    note.hidden = !coach.blocked
  }
  button.addEventListener('click', () => coach.setEnabled(!coach.enabled))
  // 記得開過時，等使用者在畫面上點任何地方（例如「開始」）才解鎖；click 在手機上才算使用者動作
  const onTap = () => coach.unlock()
  document.addEventListener('click', onTap, true)
  const offCoach = coach.onChange(render)
  const offLang = subscribe((key) => key === 'lang' && render())
  render()
  return () => {
    document.removeEventListener('click', onTap, true)
    offCoach()
    offLang()
    box.remove()
  }
}
