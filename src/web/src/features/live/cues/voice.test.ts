import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setSetting } from '@/lib/settings'
import type { Lang } from '@/lib/i18n'
import type { FeedEvent } from '../protocol'
import { VoiceCoach, WATCH_MS, type VoiceDeps } from './voice'

class FakeUtterance {
  lang = ''
  rate = 1
  onstart: (() => void) | null = null
  onend: (() => void) | null = null
  onerror: (() => void) | null = null
  text: string
  constructor(text: string) {
    this.text = text
  }
  /** 講完了（瀏覽器發 end 事件） */
  end() {
    this.onend?.()
  }
}

/** 相機軌：mute() 模擬 WebKit 218815（語音讓相機軌被靜音）。 */
class FakeTrack extends EventTarget {
  muted = false
  readyState: MediaStreamTrackState = 'live'
  mute() {
    this.muted = true
    this.dispatchEvent(new Event('mute'))
  }
}

function memoryStorage(init: Record<string, string> = {}) {
  const m = new Map(Object.entries(init))
  return {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, v),
    removeItem: (k: string) => void m.delete(k),
    dump: () => Object.fromEntries(m),
  }
}

function setup({ stored = {}, lang }: { stored?: Record<string, string>; lang?: () => Lang } = {}) {
  const spoken: FakeUtterance[] = []
  const synth = {
    speak: vi.fn((u: FakeUtterance) => {
      spoken.push(u)
      u.onstart?.()
    }),
    cancel: vi.fn(),
    speaking: false,
    pending: false,
  }
  const tracks = [new FakeTrack()]
  const restartCamera = vi.fn(async () => void tracks.push(new FakeTrack()))
  const storage = memoryStorage(stored)
  const coach = new VoiceCoach(
    { track: () => tracks.at(-1) as unknown as MediaStreamTrack, restart: restartCamera },
    {
      synth: synth as unknown as VoiceDeps['synth'],
      Utterance: FakeUtterance as unknown as typeof SpeechSynthesisUtterance,
      storage,
      ...(lang && { lang }),
    },
  )
  const texts = () => spoken.map((u) => u.text)
  return { coach, synth, spoken, texts, tracks, restartCamera, storage }
}

// D8d1（ROY-632）的事件格式：第幾組由頁面的 snapshot.setNo 給（coach.beginSet），事件本身不帶。
const ev = {
  rep: (count: number): FeedEvent => ({ type: 'rep_counted', count }),
  cue: (n: number): FeedEvent => ({
    type: 'cue', severity: 'major', rule_id: `rule_${n}`, text: { en: `fix ${n}`, zh: `改 ${n}` }, value: 13,
  }),
  setEnd: (): FeedEvent => ({ type: 'set_end', session_id: 's1' }),
}

describe('語音提示（cues/voice）', () => {
  it('關閉時（預設）完全不呼叫語音：speak、cancel 都沒叫', () => {
    const { coach, synth } = setup()
    expect(coach.enabled).toBe(false)
    coach.unlock()
    for (const e of [ev.rep(1), ev.cue(1), ev.rep(2), ev.setEnd()]) coach.onEvent(e)
    coach.setEnabled(false)
    coach.dispose()
    expect(synth.speak).not.toHaveBeenCalled()
    expect(synth.cancel).not.toHaveBeenCalled()
  })

  it('使用者點開後唸次數、提示、一組結束', () => {
    const { coach, texts } = setup()
    coach.setEnabled(true)
    coach.beginSet(1)
    for (const e of [ev.rep(1), ev.rep(2), ev.cue(1), ev.setEnd()]) coach.onEvent(e)
    expect(texts()).toEqual(['Voice on', '1', '2', 'fix 1', 'Set done. 2 reps.'])
  })

  it('一組最多播 3 則錯誤提示；下一組重新算', () => {
    const { coach, texts } = setup()
    coach.setEnabled(true)
    coach.beginSet(1)
    // 超過 3 則是故意的：狀態機或後端多送時，語音也要擋
    for (let i = 1; i <= 5; i++) coach.onEvent(ev.cue(i))
    expect(texts().filter((t) => t.startsWith('fix'))).toEqual(['fix 1', 'fix 2', 'fix 3'])
    coach.onEvent(ev.setEnd())
    coach.beginSet(1) // 同一組重複通知不重算
    coach.onEvent(ev.cue(6))
    expect(texts().filter((t) => t.startsWith('fix'))).toHaveLength(3)
    coach.beginSet(2)
    for (let i = 1; i <= 4; i++) coach.onEvent(ev.cue(i))
    expect(texts().filter((t) => t.startsWith('fix'))).toEqual(['fix 1', 'fix 2', 'fix 3', 'fix 1', 'fix 2', 'fix 3'])
  })

  it('語言跟著介面：中文介面唸中文、用 zh-TW 的聲音；切回英文就換回來', () => {
    let lang: Lang = 'zh'
    const { coach, spoken } = setup({ lang: () => lang })
    coach.setEnabled(true)
    coach.beginSet(1)
    coach.onEvent(ev.cue(1))
    coach.onEvent(ev.rep(3))
    coach.onEvent(ev.setEnd())
    lang = 'en'
    coach.beginSet(2)
    coach.onEvent(ev.cue(1))
    expect(spoken.map((u) => [u.lang, u.text])).toEqual([
      ['zh-TW', '語音開了'],
      ['zh-TW', '改 1'],
      ['zh-TW', '3'],
      ['zh-TW', '這組結束，3 下。'],
      ['en-US', 'fix 1'],
    ])
  })

  it('沒注入語言時讀設定的 lang（介面切中文，語音也中文）', () => {
    setSetting('lang', 'zh')
    try {
      const { coach, texts } = setup()
      coach.setEnabled(true)
      expect(texts()).toEqual(['語音開了'])
    } finally {
      setSetting('lang', 'en')
    }
  })

  it('記得開過，但重新整理後要等使用者點一下才發聲', () => {
    const { coach, texts } = setup({ stored: { 'gc.live.voice': 'on' } })
    expect(coach.enabled).toBe(true)
    coach.onEvent(ev.rep(1))
    expect(texts()).toEqual([])
    coach.unlock() // 使用者在畫面上點了任何地方
    coach.onEvent(ev.rep(2))
    expect(texts()).toEqual(['Voice on', '2'])
  })
})

describe('次數不排隊', () => {
  it('上一句次數還沒講完就來新的一下：先取消，只唸最新的', () => {
    const { coach, synth, spoken } = setup()
    coach.setEnabled(true)
    spoken[0]!.end() // 「語音開了」講完
    coach.onEvent(ev.rep(1))
    synth.pending = true
    coach.onEvent(ev.rep(2))
    expect(synth.cancel).toHaveBeenCalledTimes(1)
    coach.onEvent(ev.cue(1)) // 提示不會被取消
    coach.onEvent(ev.rep(3))
    expect(synth.cancel).toHaveBeenCalledTimes(1)
  })

  it('提示還在講時連來兩下：不取消（cancel 會清掉整個佇列，提示會被切掉）；提示講完才照常丟舊次數', () => {
    const { coach, synth, spoken, texts } = setup()
    coach.setEnabled(true)
    spoken[0]!.end()
    synth.speaking = true
    coach.onEvent(ev.cue(1))
    coach.onEvent(ev.rep(4))
    coach.onEvent(ev.rep(5))
    expect(synth.cancel).not.toHaveBeenCalled()
    spoken.find((u) => u.text === 'fix 1')!.end()
    coach.onEvent(ev.rep(6))
    expect(synth.cancel).toHaveBeenCalledTimes(1)
    expect(texts()).toEqual(['Voice on', 'fix 1', '4', '5', '6'])
  })
})

describe('語音讓相機中斷時（WebKit 218815）', () => {
  beforeEach(() => void vi.useFakeTimers())
  afterEach(() => void vi.useRealTimers())

  it(`語音開始後 ${WATCH_MS / 1000} 秒內相機軌被靜音：停用語音、改回文字提示、重開相機`, () => {
    const { coach, synth, texts, tracks, restartCamera, storage } = setup()
    coach.setEnabled(true)
    coach.onEvent(ev.rep(1))
    vi.advanceTimersByTime(1500)
    tracks[0]!.mute()
    expect(coach.enabled).toBe(false)
    expect(coach.blocked).toBe(true)
    expect(synth.cancel).toHaveBeenCalled()
    expect(restartCamera).toHaveBeenCalledTimes(1)
    // 之後的事件不再發聲（文字提示由 cues/text 照常顯示）
    coach.onEvent(ev.rep(2))
    coach.onEvent(ev.cue(1))
    expect(texts()).toEqual(['Voice on', '1'])
    expect(storage.dump()).toMatchObject({ 'gc.live.voice': 'off', 'gc.live.voiceBlocked': '1' })
  })

  it(`講到一半（開始超過 ${WATCH_MS / 1000} 秒、還沒講完）被靜音：也算語音害的`, () => {
    const { coach, tracks, restartCamera } = setup()
    coach.setEnabled(true)
    coach.onEvent(ev.cue(1)) // 長句子
    vi.advanceTimersByTime(WATCH_MS + 500)
    tracks[0]!.mute()
    expect(coach.enabled).toBe(false)
    expect(restartCamera).toHaveBeenCalledTimes(1)
  })

  it(`講完後 ${WATCH_MS / 1000} 秒內被靜音：也算`, () => {
    const { coach, spoken, tracks, restartCamera } = setup()
    coach.setEnabled(true)
    vi.advanceTimersByTime(5000)
    spoken[0]!.end()
    vi.advanceTimersByTime(WATCH_MS - 500)
    tracks[0]!.mute()
    expect(coach.blocked).toBe(true)
    expect(restartCamera).toHaveBeenCalledTimes(1)
  })

  it('畫面自己換掉相機軌（重開、換鏡頭）後舊軌被靜音：不算語音害的', () => {
    const { coach, tracks, restartCamera } = setup()
    coach.setEnabled(true)
    tracks.push(new FakeTrack())
    tracks[0]!.mute()
    expect(coach.enabled).toBe(true)
    expect(restartCamera).not.toHaveBeenCalled()
  })

  it('這台記得出過事：下次打開預設關、顯示原因', () => {
    const { coach, synth } = setup({ stored: { 'gc.live.voice': 'off', 'gc.live.voiceBlocked': '1' } })
    expect(coach.enabled).toBe(false)
    expect(coach.blocked).toBe(true)
    coach.unlock()
    coach.onEvent(ev.rep(1))
    expect(synth.speak).not.toHaveBeenCalled()
  })

  it('沒被靜音：語音照常，不重開相機', () => {
    const { coach, texts, restartCamera } = setup()
    coach.setEnabled(true)
    for (let i = 1; i <= 3; i++) {
      coach.onEvent(ev.rep(i))
      vi.advanceTimersByTime(2500)
    }
    expect(coach.enabled).toBe(true)
    expect(coach.blocked).toBe(false)
    expect(restartCamera).not.toHaveBeenCalled()
    expect(texts()).toEqual(['Voice on', '1', '2', '3'])
  })

  it(`講完超過 ${WATCH_MS / 1000} 秒才靜音：不算語音造成的，語音照常`, () => {
    const { coach, spoken, tracks, restartCamera, texts } = setup()
    coach.setEnabled(true)
    spoken[0]!.end()
    vi.advanceTimersByTime(WATCH_MS + 100)
    tracks[0]!.mute()
    coach.onEvent(ev.rep(1))
    expect(restartCamera).not.toHaveBeenCalled()
    expect(texts()).toEqual(['Voice on', '1'])
  })
})
