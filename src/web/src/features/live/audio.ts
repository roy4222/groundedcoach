/**
 * 即時頁的聲音（ROY-781，12/13 Boss 定案）：做對一下播英文稱讚詞、做的時候循環播背景音樂。
 * - 稱讚詞（Good、Nice、Great、Perfect）是預先生成的小 mp3（scripts/gen-praise-voice.ts），頁面打開就下載並解碼好，
 *   做對當下直接播，不在頁面上呼叫 TTS。數字、短提示、長句都不念。
 * - 做錯（ROY-796）：念那條規則的建議句（cues.ts 的 live 句，scripts/gen-cue-voice.ts 預錄到 public/audio/cue/），
 *   頁面打開就先載這個動作、這個語言的（preload）；檔不在（還沒錄）就不出聲，記一筆 voice-skip，畫面照常。
 *   稱讚、建議句都在這一下定案後才播（模型還沒回時不出聲）。同一時間只放一段（play）：新的一下優先，
 *   前一段還在念就先停掉；只有前一句建議還沒念完時，稱讚詞跳過。
 * - ROY-796 第 2 個 PR：趨勢句、整組總結（語音第 2 批，clip）同一套規則；做到一半的提醒不出聲。
 *   每段語音接自己的 GainNode：停掉時 15 ms 內把音量降到 0、20 ms 後才 stop（直接 stop 會「喀」一聲）；
 *   齒輪選單關掉語音時，正在念的那句也馬上這樣停掉（以前會念完）。
 * - 背景音樂（CC0，docs/standards/SOURCES.md）循環播放，音量比稱讚詞小；稱讚詞響的時候音樂再壓低一點。
 * - Start 之後的 3、2、1、GO 每一拍一聲嗶（beep），用振盪器現場產生，不用音檔；跟著「語音」開關。
 * - 用 Web Audio：解碼好的聲音一叫就響（HTMLAudioElement 每次播都有幾十到幾百毫秒的延遲）。
 * - 瀏覽器擋自動播放時 AudioContext 停在 suspended：頁面在第一次互動（點、按鍵）時呼叫 unlock，之後才會響。
 * - 齒輪選單的「語音」「背景音樂」兩個開關記在這個瀏覽器（localStorage），預設都開。
 * - 開發模式把自己掛在 `window.__gcLiveAudio`（e2e 看播放紀錄 log、用 tap() 錄下實際輸出的聲音）。
 */
import { useCallback, useState } from 'react'
import type { Lang, PraiseWord } from '@/lib/coach/cues'
import { clipName, clipUrl, cueVoiceName, cueVoiceUrl } from '@/lib/coach/cueVoice'

export const voiceUrl = (word: PraiseWord) => `/audio/voice/${word.toLowerCase()}.mp3`
export const BGM_URL = '/audio/bgm/juhani-junkala-level-1.mp3'
const WORDS: PraiseWord[] = ['Good', 'Nice', 'Great', 'Perfect']
/** 背景音樂的音量（稱讚詞是 1） */
const BGM_GAIN = 0.16
/** 稱讚詞響的時候音樂壓到這麼小 */
const BGM_DUCK = 0.06
/** 停掉一段語音：這麼久（秒）內音量降到 0，FADE_STOP 秒後才真的 stop（不會喀一聲） */
const FADE_SEC = 0.015
const FADE_STOP = 0.02

export type AudioEvent = { at: number; what: 'voice' | 'voice-skip' | 'voice-stop' | 'beep' | 'bgm-start' | 'bgm-stop' | 'unlock'; name?: string; state: string }

type Ctor = typeof AudioContext

/**
 * 頁面用 `useState(() => new LiveAudio())` 拿一個（建構不開任何東西），掛上去時 attach、拿掉時 detach。
 * detach 之後可以再 attach（React StrictMode 開發時會掛兩次）。
 */
export class LiveAudio {
  readonly log: AudioEvent[] = []
  private ctx: AudioContext | null = null
  private master: GainNode | null = null
  private bgmGain: GainNode | null = null
  private ready = new Map<string, AudioBuffer>()
  /** 正在念的那一段語音（建議句或稱讚詞）和它自己的音量；念完、被停掉是 null */
  private speaking: { src: AudioBufferSourceNode; gain: GainNode; name: string; kind: 'cue' | 'praise' } | null = null
  private loading = new Map<string, Promise<AudioBuffer | null>>()
  private bgm: AudioBufferSourceNode | null = null
  private wantBgm = false
  private voiceOn = true
  private musicOn = true
  /** preload 給的其他語音網址（建議句） */
  private extra: string[] = []

  /** 開 AudioContext、下載並解碼稱讚詞和背景音樂。已經開了就不再開。 */
  attach() {
    if (this.ctx) return
    const AC: Ctor | undefined = globalThis.AudioContext ?? (globalThis as unknown as { webkitAudioContext?: Ctor }).webkitAudioContext
    if (!AC) return
    const ctx = (this.ctx = new AC({ latencyHint: 'interactive' }))
    this.master = ctx.createGain()
    this.master.connect(ctx.destination)
    this.bgmGain = ctx.createGain()
    this.bgmGain.gain.value = BGM_GAIN
    this.bgmGain.connect(this.master)
    ctx.onstatechange = () => this.sync()
    this.ready = new Map()
    this.loading = new Map()
    for (const w of WORDS) void this.load(voiceUrl(w))
    for (const u of this.extra) void this.load(u)
    void this.load(BGM_URL)
    if (import.meta.env.DEV) (globalThis as unknown as { __gcLiveAudio?: LiveAudio }).__gcLiveAudio = this
  }

  /** 停音樂和正在念的語音、關 AudioContext。 */
  detach() {
    this.stopBgm()
    this.stopSpeaking()
    const ctx = this.ctx
    this.ctx = null
    this.master = null
    this.bgmGain = null
    if (ctx && ctx.state !== 'closed') void ctx.close()
  }

  /** 第一次互動時呼叫：瀏覽器擋了自動播放，這時才放行。 */
  unlock() {
    if (!this.ctx || this.ctx.state !== 'suspended') return
    void this.ctx.resume().then(() => this.note('unlock'))
  }

  /** 齒輪選單的開關。關掉語音時正在念的那句馬上停（淡出），不念完（ROY-796 審查）。 */
  setPrefs(p: { voice: boolean; music: boolean }) {
    this.voiceOn = p.voice
    this.musicOn = p.music
    if (!p.voice) this.stopSpeaking()
    this.sync()
  }

  /** 正在做（直播中）：背景音樂開；停了、播完、離開：關。 */
  setActive(on: boolean) {
    this.wantBgm = on
    this.sync()
  }

  /**
   * 頁面打開時先下載解碼的其他語音（ROY-796：這個動作、這個語言的建議句）。還沒 attach 就先記著，attach 時再載。
   * 檔不在（還沒錄：dev server、部署站都回首頁的 HTML）就當沒有，不報錯。
   */
  preload(urls: readonly string[]) {
    this.extra = [...urls]
    if (this.ctx) for (const u of this.extra) void this.load(u)
  }

  /** 做對一下：播稱讚詞。聲音還沒解碼好、被擋、關了語音都不響（回 false）。 */
  praise(word: PraiseWord): boolean {
    return this.play(voiceUrl(word), word, 'praise')
  }

  /** 做錯一下（ROY-796）：播這條規則的建議句（public/audio/cue/）。檔不在、還沒解碼好、被擋、關了語音都不響（回 false）。 */
  cue(exercise: string, rule: string, lang: Lang): boolean {
    return this.play(cueVoiceUrl(exercise, rule, lang), `cue:${cueVoiceName(exercise, rule, lang)}`, 'cue')
  }

  /** 語音第 2 批（ROY-796 C）：趨勢句、整組總結（key 見 cueVoice.ts）。和建議句同一套（不被稱讚詞切掉）；檔不在就不響（回 false）。 */
  clip(key: string, lang: Lang): boolean {
    return this.play(clipUrl(key, lang), `cue:${clipName(key, lang)}`, 'cue')
  }

  /**
   * 同一時間只放一段語音（ROY-796 審查 P1：建議句 2–5 秒，一下約 3 秒，模型回應又會浮動，兩句會疊在一起）：
   * - 新的一下優先：要播的時候前一段還在念，就先停掉前一段（記一筆 voice-stop）。
   * - 例外：前一段是建議句還沒念完，這次是稱讚詞，就不念稱讚（記一筆 voice-skip），不把建議句切掉。
   */
  private play(url: string, name: string, kind: 'cue' | 'praise'): boolean {
    const ctx = this.ctx
    const buf = this.ready.get(url)
    if (!ctx || !this.master || !this.voiceOn || ctx.state !== 'running' || !buf || (kind === 'praise' && this.speaking?.kind === 'cue')) {
      this.note('voice-skip', name)
      return false
    }
    this.stopSpeaking()
    const src = ctx.createBufferSource()
    src.buffer = buf
    // 每段語音自己的音量（ROY-796 審查）：停掉時淡出，不直接切
    const gain = ctx.createGain()
    gain.connect(this.master)
    src.connect(gain)
    const now = { src, gain, name, kind }
    this.speaking = now
    src.onended = () => {
      if (this.speaking === now) this.speaking = null
      src.disconnect()
      gain.disconnect()
    }
    src.start()
    if (this.bgmGain) {
      const g = this.bgmGain.gain
      g.cancelScheduledValues(ctx.currentTime)
      g.setTargetAtTime(BGM_DUCK, ctx.currentTime, 0.03)
      g.setTargetAtTime(BGM_GAIN, ctx.currentTime + buf.duration, 0.15)
    }
    this.note('voice', name)
    return true
  }

  /**
   * 停掉正在念的那一段（有的話），記一筆 voice-stop。直接 stop() 會在波形中間切斷、「喀」一聲（ROY-796 審查）：
   * 先在 FADE_SEC 內把它自己的音量降到 0，FADE_STOP 後才 stop；節點在 onended 才拆。AudioContext 已經關了就直接拆。
   */
  private stopSpeaking() {
    const s = this.speaking
    if (!s) return
    this.speaking = null
    const ctx = this.ctx
    try {
      if (ctx && ctx.state !== 'closed') {
        const now = ctx.currentTime
        const g = s.gain.gain
        g.cancelScheduledValues(now)
        g.setValueAtTime(g.value, now)
        g.linearRampToValueAtTime(0, now + FADE_SEC)
        s.src.stop(now + FADE_STOP)
      } else {
        s.src.stop()
        s.src.disconnect()
        s.gain.disconnect()
      }
    } catch {
      // 已經停了
    }
    this.note('voice-stop', s.name)
  }

  /** 倒數的嗶聲：3、2、1 是短的低音，GO 是長一點的高音（像賽車遊戲起跑）。瀏覽器還沒放行時排著，放行就響。 */
  beep(kind: 'tick' | 'go') {
    const ctx = this.ctx
    if (!ctx || !this.master || !this.voiceOn) return
    const t = ctx.currentTime
    const dur = kind === 'go' ? 0.45 : 0.16
    const osc = ctx.createOscillator()
    const env = ctx.createGain()
    osc.type = 'square'
    osc.frequency.value = kind === 'go' ? 1046.5 : 523.25
    env.gain.setValueAtTime(0, t)
    env.gain.linearRampToValueAtTime(0.18, t + 0.01)
    env.gain.setValueAtTime(0.18, t + dur - 0.05)
    env.gain.linearRampToValueAtTime(0, t + dur)
    osc.connect(env)
    env.connect(this.master)
    osc.start(t)
    osc.stop(t + dur + 0.02)
    this.note('beep', kind)
  }

  /** 開發用：把實際輸出的聲音接一份到 MediaStream（e2e 用 MediaRecorder 錄下來，證明真的有響）。 */
  tap(): MediaStream | null {
    if (!this.ctx || !this.master) return null
    const dest = this.ctx.createMediaStreamDestination()
    this.master.connect(dest)
    return dest.stream
  }

  private note(what: AudioEvent['what'], name?: string) {
    this.log.push({ at: performance.now(), what, name, state: this.ctx?.state ?? 'none' })
  }

  private load(url: string): Promise<AudioBuffer | null> {
    const cached = this.loading.get(url)
    if (cached) return cached
    const ctx = this.ctx!
    const ready = this.ready
    const p = fetch(url)
      .then((r) => (r.ok && !r.headers.get('content-type')?.includes('text/html') ? r.arrayBuffer() : Promise.reject(new Error(`audio missing: ${url}`))))
      .then((data) => ctx.decodeAudioData(data))
      .then((buf) => {
        ready.set(url, buf)
        this.sync()
        return buf
      })
      .catch(() => null)
    this.loading.set(url, p)
    return p
  }

  private sync() {
    const should = this.wantBgm && this.musicOn && this.ctx?.state === 'running'
    if (should && !this.bgm) this.startBgm()
    if (!should && this.bgm) this.stopBgm()
  }

  private startBgm() {
    const buf = this.ready.get(BGM_URL)
    if (!this.ctx || !this.bgmGain || !buf) return // 還沒解碼好：解碼好時 load 會再 sync 一次
    const src = this.ctx.createBufferSource()
    src.buffer = buf
    src.loop = true
    src.connect(this.bgmGain)
    src.start()
    this.bgm = src
    this.note('bgm-start')
  }

  private stopBgm() {
    if (!this.bgm) return
    try {
      this.bgm.stop()
    } catch {
      // 已經停了
    }
    this.bgm.disconnect()
    this.bgm = null
    this.note('bgm-stop')
  }
}

const PREF_KEY = { voice: 'gc.live.voice', music: 'gc.live.music' } as const
export type SoundPref = keyof typeof PREF_KEY

function readPref(key: SoundPref): boolean {
  try {
    return globalThis.localStorage?.getItem(PREF_KEY[key]) !== '0'
  } catch {
    return true
  }
}

/** 齒輪選單的聲音開關：預設開，記在這個瀏覽器。 */
export function useSoundPref(key: SoundPref): [boolean, (on: boolean) => void] {
  const [on, setOn] = useState(() => readPref(key))
  const set = useCallback(
    (v: boolean) => {
      setOn(v)
      try {
        globalThis.localStorage?.setItem(PREF_KEY[key], v ? '1' : '0')
      } catch {
        // 存不進去就只在這次有效
      }
    },
    [key],
  )
  return [on, set]
}
