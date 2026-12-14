/**
 * 即時頁的教練泡泡同一時間只放一句（ROY-781）：這裡決定現在是哪一句（純函式）。
 * 1. 這組還在做、已經數到 1 下：最新那一下的那一句（`@/lib/coach/live` 挑的：稱讚、要改、長句、看不清楚），
 *    前面帶「第 N 下：」（ROY-796：每一則回饋綁定次數）。最新那一下還在等模型（judging）：「第 N 下：判斷中…」，
 *    結果回來才稱讚或糾正，不先誇再改口。
 * 2. 這組做完了（次數歸零、範例片播完、按了結束）：送 AI 教練的進度，查核回來就是一句總結（setSummary）＋「看完整總結」。
 * 3. 按了結束但 0 下（沒送）：停了，按「重新開始」。
 * 4. 還沒開始：一句開場。還沒按 Start：叫你按 Start；暫停中：準備好按繼續（這兩個最優先）。
 * ROY-796 第 2 個 PR：做對時講的趨勢句（kind trend）一樣帶「第 N 下：」；做到一半的提醒不換掉這一句，放在泡泡下面（midAlert）。
 */
import { MID } from '@/lib/coach/cues'
import type { CoachSay } from '@/lib/coach/live'
import { setSummary } from '@/lib/coach/live'
import { pick, type Lang } from '@/lib/i18n'
import liveStrings from '@/lib/live/strings'
import type { ExerciseId } from '@/lib/live/types'
import type { BubbleTone } from '@/components/coach/SpeechBubble'
import type strings from './strings'
import { fill } from './strings'
import type { CoachState } from './useCoach'
import type { MidAlert } from './useRepFeed'

type T = Record<keyof typeof strings.en, string>

export type BubbleLine = {
  tone: BubbleTone
  kind: CoachSay['kind'] | 'judging' | 'status' | 'summary' | 'idle' | 'ready' | 'paused' | 'stopped'
  text: string
  /** 有這組的報告可以看：sessionId（泡泡下面放「看完整總結」） */
  sessionId?: string
}

export type BubbleInput = {
  /** 最新一下的那一句（這組還沒有就是 null） */
  say: CoachSay | null
  /** 畫面上這組現在幾下 */
  reps: number
  /** 這組做完了：範例片播完、按了「結束並看總結」 */
  setOver: boolean
  /** 按了「結束並看總結」但 0 下，什麼都沒送 */
  stoppedEmpty: boolean
  /** 還沒按 Start（或正在倒數） */
  ready?: boolean
  /** 暫停中 */
  paused?: boolean
  /** 最新那一下還沒講（在等模型）：第幾下（useRepFeed 的 judging） */
  judging?: number | null
  coach: CoachState
  t: T
  lang: Lang
}

/** 一下的那一句，前面帶第幾下。 */
const repLine = (say: CoachSay, t: T): BubbleLine => ({ tone: say.tone, kind: say.kind, text: fill(t.bubbleRep, { n: say.n, text: say.text }) })

export function bubbleLine({ say, reps, setOver, stoppedEmpty, ready = false, paused = false, judging = null, coach, t, lang }: BubbleInput): BubbleLine {
  if (paused) return { tone: 'info', kind: 'paused', text: t.bubblePaused }
  if (ready) return { tone: 'info', kind: 'ready', text: t.bubbleReady }
  if (judging != null && reps > 0 && !setOver) return { tone: 'info', kind: 'judging', text: fill(t.bubbleJudging, { n: judging }) }
  if (say && reps > 0 && !setOver) return repLine(say, t)
  if (stoppedEmpty) return { tone: 'info', kind: 'stopped', text: t.bubbleStopped }
  switch (coach.phase) {
    case 'uploading':
      return { tone: 'info', kind: 'status', text: fill(t.bubbleUploading, { n: coach.reps, pct: Math.round(coach.progress * 100) }) }
    case 'running':
      return { tone: 'info', kind: 'status', text: fill(t.bubbleChecking, { n: coach.reps }) }
    case 'failed':
      return { tone: 'unseen', kind: 'status', text: fill(t.bubbleFailed, { msg: coach.message }) }
    case 'declined':
      return { tone: 'info', kind: 'status', text: fill(t.declinedSet, { n: coach.reps }) }
    case 'done':
      return coach.report
        ? { tone: 'info', kind: 'summary', text: setSummary(coach.report, lang), sessionId: coach.sessionId }
        : { tone: 'unseen', kind: 'summary', text: coach.problem === 'broken' ? t.broken : t.missing, sessionId: coach.sessionId }
    default:
      if (say) return repLine(say, t)
      return { tone: 'info', kind: 'idle', text: t.bubbleIdle }
  }
}

export type MidAlertInput = {
  /** 最近一次做到一半的提醒（useRepFeed 的 alert） */
  alert: MidAlert | null
  /** 畫面上這組現在幾下（已結算） */
  reps: number
  exercise: ExerciseId
  setOver: boolean
  paused: boolean
  t: T
  lang: Lang
}

/**
 * 做到一半的提醒（ROY-796 A）：泡泡下面的小字，不換掉上一下的那一句。「第 N 下：」＋cues.ts 的 mid 句（不寫數字）。
 * 那一下結算了（之後泡泡會講那一下的定案）、暫停、這組做完就不顯示。只顯示、不出聲。
 */
export function midAlert({ alert, reps, exercise, setOver, paused, t, lang }: MidAlertInput): (MidAlert & { text: string }) | null {
  if (!alert || alert.n <= reps || setOver || paused) return null
  const text = MID[exercise]?.[alert.rule]?.[lang] ?? pick(liveStrings, lang)[`check_${alert.rule}`]
  return { ...alert, text: fill(t.bubbleRep, { n: alert.n, text }) }
}

/** 這組做了多久：mm:ss。 */
export function clock(sec: number): string {
  const s = Math.max(0, Math.floor(sec))
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}
