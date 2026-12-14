/**
 * 每結算一下就產生「這一下」的事件（ROY-781）：畫面中央跳的次數、教練要講的那一句（`@/lib/coach/live`）、稱讚語音。
 * - 直接訂閱 LiveSession：規則引擎每 0.15 秒重算，次數一變多，在同一個呼叫裡記下結算時間（performance.now）。
 *   之後畫面畫出次數的時間由 RepPop 量，兩個相減就是「規則結算 → 次數出現」的延遲（recordLatency）。
 * - 第 3a 階段（每一下問決策模型，`./repJudge`）：次數照樣在結算時馬上跳（pop，say 先是 null＝中性的顏色）；
 *   顏色、分數、教練那一句、Coach G 的反應等模型（最多 1.5 秒），回來才把這一下餵給教練。
 *   餵給教練的是套上模型看法的檢查（applyModel）：只有兩邊都說錯才算錯，「同一條規則連錯 2 下才講長句」也只算這幾下。
 *   照下數依序餵：後一下的結果先回來，就等前一下（前一下最多也只等到它的 1.5 秒）。
 *   沒問模型（沒同意、這組 404 過）的那一下馬上照規則，和第 1 階段一樣。
 * - 中央次數的顏色（tone，ROY-793）一知道就給，不等教練依序講到這一下：沒問模型的那一下結算時就照規則；
 *   有問的那一下自己的結果一回來就上色（教練那一句、Coach G 的反應照樣照下數依序）。
 *   以前卡在前一下後面的那一下先中性、前一下回來才變色，沒問模型的那一下動畫會從頭再彈一次（#127 審查 P2-5b）。
 * - 次數歸零（這組結束、換下一組）時教練重來：長句數、講過的規則、連續做對都重算；還沒回的結果丟掉，judge 換新的 set_key。
 * - 同一次重算一次多了兩下以上（很少見）：每一下都餵給教練，畫面只跳最後一下。
 * - ROY-796（Boss 12/14 07:33）：最新那一下還沒講時給 judging（泡泡寫「第 N 下：判斷中…」，不留著前一下的稱讚）；
 *   每一下記下定案時間 judgedAt 和依據 source（model／rule-timeout／rule-only），畫面寫在 data-judged-at、data-judge-source。
 * - ROY-796 第 2 個 PR：
 *   - B：做到一半的這一下（analysis.pending）過了到位就叫 peak 一次（第 n 下＝已結算的下數＋1，RepJudge.peak 送幀）；
 *     送出去的時間記在這一下（peakSentAt，小卡的 data-peak-sent-at，量「到位→定案」用）。換組重新算。
 *   - A：做到一半就看得出來的檢查一超過門檻就提醒（alert：第幾下、哪一條），同一下同一條只提醒一次；只提醒、不扣分、不定案，
 *     不出聲。換組清掉。
 *   - C：教練吃整個 rep（時間、幅度、左右，算整組趨勢），Profile 每一下從 profile() 讀（背景晚到也不用重建）。
 */
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { DEFAULT_PROFILE, type CoachProfile } from '@/lib/coach/insights'
import { createRepCoach, repTone, type CoachSay, type ModelRep, type RepTone } from '@/lib/coach/live'
import type { Lang } from '@/lib/i18n'
import { applyModel } from '@/lib/live/repJudge'
import type { CheckId, ExerciseId, LiveAnalysis, PendingRep, Rep } from '@/lib/live/types'
import type { PeakAt } from './repJudge'
import type { LiveSession } from './session'

/**
 * 這一下怎麼定案的（ROY-796，主腦量延遲用；畫面上寫在 data-judge-source）：
 * model＝模型在等待時間內回了、套上模型看法；rule-timeout＝問了但沒有模型結果（逾時、出錯、404、不合合約），照規則；
 * rule-only＝這一下不問模型（沒同意、這組遇過 404、這個動作沒有規則可送、第 31 下以後），結算時就照規則定案。
 */
export type JudgeSource = 'model' | 'rule-timeout' | 'rule-only'

export type RepEvent = {
  /** 這組第幾下（從 1 開始） */
  n: number
  /** 教練這一下講的那一句；還在等模型時是 null（中央的次數先用中性的顏色） */
  say: CoachSay | null
  /** 這一下有問模型（先中性、結果回來才變色） */
  waited: boolean
  /** 這一下的顏色（套上模型看法的檢查）；還在等模型是 null。沒問模型的那一下結算時就有 */
  tone: RepTone | null
  /** 規則結算、這一下第一次出現在重算結果裡的時間（performance.now） */
  settledAt: number
  /** 這一下的結束點（影片或鏡頭時間）到結算那一幀隔了幾秒：結算本身要等放到底後再過一小段 */
  repEndToSettleSec: number
  /** 決策模型對這一下的看法（照總結頁的 itemOutcome 換成每一項對、錯、看不清楚）；沒問、沒回、逾時是 null */
  model: ModelRep | null
  /** 這一下定案（顏色知道了）的時間（performance.now）；還在等模型是 null。沒問模型的那一下＝settledAt */
  judgedAt: number | null
  /** 這一下怎麼定案的；還在等模型是 null */
  source: JudgeSource | null
}

/**
 * 面板每一下的狀態：pending＝還在等模型（小卡用中性樣式）；model＝套到這一下檢查上的模型看法；
 * waited＝這一下有問模型；settledAt、judgedAt、source 同 RepEvent（小卡的 data-* 屬性、細節裡的 MCP 呼叫狀態用）；
 * peakSentAt＝到位時送 peak 的時間（performance.now，ROY-796 B），這一下沒送 peak 是 undefined。
 */
export type RepVerdict = { pending: boolean; model: ModelRep | null; waited: boolean; settledAt: number; judgedAt: number | null; source: JudgeSource | null; peakSentAt?: number }

/** 做到一半的提醒（ROY-796 A）：第幾下（還沒結算的那一下）、哪一條規則。 */
export type MidAlert = { n: number; rule: CheckId }

export type RepFeed = {
  /** 最新結算的那一下（畫面中央跳的次數） */
  pop: RepEvent | null
  /** 最新一句教練講的話（say 一定有）：泡泡、Coach G 的反應 */
  say: RepEvent | null
  /** 這組每一下的狀態，和 analysis.reps 同一個順序 */
  verdicts: RepVerdict[]
  /**
   * 最新那一下還沒講（ROY-796）：在等模型，或前一下還在等、照下數排在後面。泡泡這時寫「第 N 下：判斷中…」，
   * 不留著前一下的稱讚（Boss：做錯的那一下畫面還在說 Nice）。都講了是 null。
   */
  judging: number | null
  /** 最近一次做到一半的提醒（ROY-796 A）；這組還沒有、換組後是 null。畫面只在那一下還沒結算時顯示（bubble.ts 的 midAlert） */
  alert: MidAlert | null
}

const EMPTY_FEED: RepFeed = { pop: null, say: null, verdicts: [], judging: null, alert: null }

/** 問模型：回最多 1.5 秒就有結果的 Promise；這一下不問回 null（馬上照規則）。見 RepJudge.ask。 */
export type AskModel = (n: number, rep: Rep) => Promise<ModelRep | null> | null
/** 第 n 下過了到位：先送幀（ROY-796 B），回 true＝送出去了。見 RepJudge.peak。 */
export type PeakModel = (n: number, at: PeakAt) => boolean

/**
 * 每一下量到的延遲；開發模式另外掛在 window.__gcRepLatency。
 * settleToCommitMs：規則結算到次數掛進畫面（React 提交，下一個畫面就畫出來）；settleToPaintMs：到下一個畫面真的來（看機器的畫面節奏）。
 * tone：次數掛進畫面時的顏色（等模型時是 pending）。
 */
export type RepLatency = { n: number; tone: RepTone | 'pending'; settleToCommitMs: number; settleToPaintMs: number; repEndToSettleSec: number }
export const repLatencies: RepLatency[] = []

export function recordLatency(x: RepLatency) {
  repLatencies.push(x)
  if (import.meta.env.DEV) {
    ;(globalThis as unknown as { __gcRepLatency?: RepLatency[] }).__gcRepLatency = repLatencies
    console.debug(`[live] rep ${x.n} ${x.tone}: settle→commit ${x.settleToCommitMs.toFixed(1)} ms, settle→paint ${x.settleToPaintMs.toFixed(1)} ms, rep end→settle ${x.repEndToSettleSec.toFixed(2)} s`)
  }
}

type Entry = {
  n: number
  rep: Rep
  settledAt: number
  repEndToSettleSec: number
  waited: boolean
  done: boolean
  model: ModelRep | null
  say: CoachSay | null
  judgedAt: number | null
  peakSentAt?: number
}

/** 這一下的顏色：還在等模型是 null，不然照套上模型看法的檢查（和教練那一句的 tone 一樣）。 */
const toneOf = (e: Entry): RepTone | null => (e.done ? repTone({ checks: applyModel(e.rep.checks, e.model) }) : null)
const sourceOf = (e: Entry): JudgeSource | null => (!e.done ? null : !e.waited ? 'rule-only' : e.model ? 'model' : 'rule-timeout')

export type RepFeedOptions = {
  exercise: ExerciseId
  lang: Lang
  ask?: AskModel
  /** 做到一半的這一下過了到位：先送幀（ROY-796 B） */
  peak?: PeakModel
  /** 教練參考的 Profile（ROY-796 C），每一下讀一次；不給＝新手、無傷病 */
  profile?: () => CoachProfile
  /** 次數歸零（這組結束）：judge 換新的 set_key */
  onSetReset?: () => void
  /** 狀態變了；said＝這次剛講的那一句（稱讚語音用），沒有是 null */
  onChange: (feed: RepFeed, said: RepEvent | null) => void
  now?: () => number
}

/** 不碰 React 的核心（測試直接餵 analysis）：useRepFeed 每次 session 重算就呼叫 update。 */
export function createRepFeed(o: RepFeedOptions) {
  const coach = createRepCoach({ exercise: o.exercise, lang: o.lang, profile: o.profile })
  const now = o.now ?? (() => performance.now())
  let seen = 0
  let gen = 0
  let disposed = false
  let entries: Entry[] = []
  /** 下一個要餵給教練的（照下數依序） */
  let head = 0
  let feed: RepFeed = EMPTY_FEED
  /** 這組叫過 peak 的那幾下（送出去的記時間，沒送的記 undefined）；換組清掉 */
  let peaked = new Map<number, number | undefined>()
  /** 這組每一下提醒過的規則；換組清掉 */
  let alerted = new Map<number, Set<CheckId>>()
  let alert: MidAlert | null = null

  const event = (e: Entry): RepEvent => ({
    n: e.n,
    say: e.say,
    waited: e.waited,
    tone: toneOf(e),
    settledAt: e.settledAt,
    repEndToSettleSec: e.repEndToSettleSec,
    model: e.model,
    judgedAt: e.judgedAt,
    source: sourceOf(e),
  })

  /** 前面的都有結果了，就依序餵給教練；回最後講的那一句。 */
  const flush = (): RepEvent | null => {
    let said: RepEvent | null = null
    while (head < entries.length && entries[head].done) {
      const e = entries[head++]
      // 教練吃整個 rep（ROY-796 C：時間、幅度、左右算整組趨勢），檢查換成套上模型看法的
      e.say = coach.next({ ...e.rep, checks: applyModel(e.rep.checks, e.model) }, e.n)
      said = event(e)
    }
    return said
  }

  const publish = (said: RepEvent | null, pop: RepEvent | null) => {
    const latest = entries.at(-1)
    feed = {
      pop,
      say: said ?? feed.say,
      verdicts: entries.map((e) => ({ pending: !e.done, model: e.model, waited: e.waited, settledAt: e.settledAt, judgedAt: e.judgedAt, source: sourceOf(e), peakSentAt: e.peakSentAt })),
      judging: latest && !latest.say ? latest.n : null,
      alert,
    }
    o.onChange(feed, said)
  }

  /**
   * 做到一半的第 n 下（ROY-796）：過了到位就叫 peak 一次（B）；做到一半就看得出來的檢查新標了要改就提醒（A）。
   * 回 true＝有新的提醒（要通知畫面）。
   */
  const watchPending = (n: number, p: PendingRep, at: number): boolean => {
    if (p.pastTop && p.top !== null && o.peak && !peaked.has(n)) peaked.set(n, o.peak(n, { start: p.start, top: p.top, now: at }) ? now() : undefined)
    const said = alerted.get(n) ?? new Set<CheckId>()
    const fresh = p.checks.filter((c) => c.outcome === 'fix' && !said.has(c.id))
    if (!fresh.length) return false
    for (const c of fresh) said.add(c.id)
    alerted.set(n, said)
    alert = { n, rule: fresh[0].id }
    return true
  }

  return {
    update(snap: { analysis: LiveAnalysis | null; now: number }) {
      if (disposed) return
      const reps = snap.analysis?.reps ?? []
      const pending = snap.analysis?.pending ?? null
      if (reps.length === 0) {
        if (seen > 0) {
          coach.reset()
          gen++
          entries = []
          head = 0
          peaked = new Map()
          alerted = new Map()
          alert = null
          o.onSetReset?.()
          // 還在等模型的那一下不會有結果了：中央的次數收起來，不要停在中性色
          publish(null, feed.pop?.tone ? feed.pop : null)
        }
        seen = 0
        if (pending && watchPending(1, pending, snap.now)) publish(null, feed.pop)
        return
      }
      if (reps.length <= seen) {
        seen = reps.length
        entries.length = Math.min(entries.length, seen)
        head = Math.min(head, seen)
        if (pending && watchPending(seen + 1, pending, snap.now)) publish(null, feed.pop)
        return
      }
      const settledAt = now()
      const my = gen
      for (let i = seen; i < reps.length; i++) {
        const e: Entry = { n: i + 1, rep: reps[i], settledAt, repEndToSettleSec: snap.now - reps[i].end, waited: false, done: true, model: null, say: null, judgedAt: settledAt, peakSentAt: peaked.get(i + 1) }
        const answer = o.ask?.(e.n, reps[i]) ?? null
        if (answer) {
          e.waited = true
          e.done = false
          e.judgedAt = null
          // 每一下的結果只寫回自己這一下（e）；逾時之後晚到的 200 早被 RepJudge.ask 的等待吃掉，不會再到這裡
          const settle = (model: ModelRep | null) => {
            if (disposed || my !== gen || e.done) return
            e.done = true
            e.model = model
            e.judgedAt = now()
            const said = flush()
            const last = entries.at(-1)
            publish(said, last ? event(last) : null)
          }
          answer.then(settle, () => settle(null))
        }
        entries[i] = e
      }
      entries.length = reps.length
      seen = reps.length
      // 同一次重算裡下一下已經在做（很少見：直接進 active）：一樣看要不要送 peak、提醒
      if (pending) watchPending(seen + 1, pending, snap.now)
      const said = flush()
      publish(said, event(entries.at(-1)!))
    },
    dispose() {
      disposed = true
    },
  }
}

type FeedState = { session: LiveSession; feed: RepFeed } | null

/**
 * 放這一頁的 feed 的小 store（給 useSyncExternalStore）。ROY-796：細節預設打開後，面板每 0.15 秒要畫的東西變多；
 * 以前用 useState，次數的更新排在一般優先，和 session 快照（useSyncExternalStore，同步優先）分兩次畫，
 * 中間瀏覽器常先畫一個畫面，機器忙時結算到次數掛上去多等約 100 毫秒。改成同一種 store，和快照在同一次同步重畫裡一起掛上去。
 */
function feedStore() {
  let state: FeedState = null
  const listeners = new Set<() => void>()
  return {
    get: () => state,
    set(next: FeedState) {
      state = next
      for (const fn of [...listeners]) fn()
    },
    subscribe(fn: () => void) {
      listeners.add(fn)
      return () => void listeners.delete(fn)
    },
  }
}

export type UseRepFeedOptions = {
  exercise: ExerciseId
  lang: Lang
  onRep?: (e: RepEvent) => void
  ask?: AskModel
  peak?: PeakModel
  onSetReset?: () => void
  /** 教練參考的 Profile（ROY-796 C）；背景晚到時只換掉這個，不重建（不會把這組做到一半的重來） */
  profile?: CoachProfile
}

export function useRepFeed(session: LiveSession | null, { exercise, lang, onRep, ask, peak, onSetReset, profile }: UseRepFeedOptions): RepFeed {
  // 記下狀態屬於哪個 session：換 session（換來源、重新開始）時，上一個的最後一下不再顯示
  const [store] = useState(feedStore)
  const state = useSyncExternalStore(store.subscribe, store.get)
  const onRepRef = useRef(onRep)
  const profileRef = useRef(profile)
  useEffect(() => {
    onRepRef.current = onRep
    profileRef.current = profile
  }, [onRep, profile])

  useEffect(() => {
    if (!session) return
    const core = createRepFeed({
      exercise,
      lang,
      ask,
      peak,
      onSetReset,
      profile: () => profileRef.current ?? DEFAULT_PROFILE,
      onChange: (feed, said) => {
        store.set({ session, feed })
        if (said) onRepRef.current?.(said)
      },
    })
    const check = () => core.update(session.getSnapshot())
    check()
    const off = session.subscribe(check)
    return () => {
      off()
      core.dispose()
    }
  }, [store, session, exercise, lang, ask, peak, onSetReset])

  return state && state.session === session ? state.feed : EMPTY_FEED
}
