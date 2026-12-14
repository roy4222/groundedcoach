import { TriangleAlert } from 'lucide-react'
import { useMemo, type ReactNode } from 'react'
import { Link } from 'react-router'
import { AngleCurve, type CurveBand } from '@/components/hud/AngleCurve'
import { BigAngle, CheckList, Details, LiveReadout, NUM, NumberGrid, Panel, Phases, SectionTitle } from '@/components/hud/blocks'
import { RepStrip, type RepCard } from '@/components/hud/RepStrip'
import { WHY } from '@/lib/coach/cues'
import { DEFAULT_PROFILE, repStats, romTarget, trendLine, trendOf, TREND_REPS, UNEVEN_DEG, type CoachProfile } from '@/lib/coach/insights'
import { liveLine, tempoOf } from '@/lib/coach/live'
import { repVerdicts } from '@/lib/coach/lines'
import { reportScore } from '@/lib/coach/summary'
import { useLang, useStrings, type Lang } from '@/lib/i18n'
import { EXERCISES } from '@/lib/live/exercises'
import { applyModel } from '@/lib/live/repJudge'
import liveStrings from '@/lib/live/strings'
import type { CheckResult, ExerciseId, Rep } from '@/lib/live/types'
import { useLiveNewTab } from '@/lib/live/useLiveNewTab'
import { liveRepScore, liveSetScore } from './score'
import type { SessionSnapshot } from './session'
import { isLowFps } from './stats'
import strings, { fill } from './strings'
import type { CoachState } from './useCoach'
import type { RepVerdict } from './useRepFeed'

type T = Record<keyof typeof strings.en, string>

const deg = (v: number | null | undefined) => (v == null ? null : `${Math.round(v)}°`)
/** 檢查的值：秒、比值（深蹲「髖先抬」的髖÷肩上升速度，沒有單位；肩沒在升時是無限大）、其他是角度。 */
function checkValue(c: Pick<CheckResult, 'metric'>, v: number): string {
  if (c.metric === 'eccentric_sec') return `${v.toFixed(1)} s`
  if (c.metric === 'hip_rise_ratio') return Number.isFinite(v) ? v.toFixed(1) : '∞'
  return `${Math.round(v)}°`
}

/**
 * 即時頁的分數標頭（驗收第 5 項：手機和查核後的寬螢幕，「啞鈴二頭彎舉」被右邊的分數擠成「啞鈴二頭彎／舉」）。
 * 和共用的 ScoreHeader 一樣是左邊動作名、右邊 56 px 分數，差在：
 * - 分數下面的說明（例：「這組分數（AI 教練查核後）」，比分數寬很多）移到第二列和「這組 N 下」同一列，不再佔標題那一列的寬度。
 * - 動作名不在字中間斷行（keep-all）；和分數放不下同一列時，分數換到下一列。英文名照空白換行。
 *   名稱長到自己一列都放不下（很窄的螢幕）才在字中間斷，不超出面板。
 * - 動作名 40 px，螢幕窄於 400 px 時跟著縮（最小 30 px），常見的手機寬度六個字和分數放得下同一列。
 * 報告頁的標頭還是用共用的 ScoreHeader（報告頁不在這張卡的範圍）。
 */
function LiveScoreHeader({ title, sub, score, unit, label }: { title: string; sub: string; score: ReactNode; unit?: string; label?: string }) {
  return (
    <header>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <h1 className={`${NUM} max-w-full flex-1 text-[clamp(30px,10vw,40px)] tracking-wide break-keep wrap-break-word uppercase`}>{title}</h1>
        <div className="ml-auto shrink-0 text-right">
          <span className={`${NUM} text-[56px]`}>{score}</span>
          {unit && <span className="text-lg text-(--gc-accent)">{unit}</span>}
        </div>
      </div>
      <div className="mt-1 flex flex-wrap items-baseline justify-between gap-x-3">
        <p className="text-[15px] opacity-70">{sub}</p>
        {label && <p className="ml-auto text-right text-xs opacity-50">{label}</p>}
      </div>
    </header>
  )
}

type Report = NonNullable<Extract<CoachState, { phase: 'done' }>['report']>

/** 查核後的每下小卡（報告 reps[]）：✓＝沒問題、?＝無法判斷，要改的寫「1 項要改」＋規則名。 */
function verifiedCards(report: Report, t: T, lang: Lang): RepCard[] {
  return repVerdicts(report, lang).map((v) =>
    v.status === 'fix'
      ? { n: v.n, value: v.issues, unit: t.unitFix, segs: v.segs, note: v.names.join(t.checkSep) }
      : { n: v.n, value: v.status === 'ok' ? '✓' : '?', segs: v.segs, note: v.status === 'ok' ? t.noteOk : t.noteUnsure },
  )
}

/**
 * 小卡的速度條（ROY-781）：這一下的下放（深蹲是下蹲）秒數對門檻，不寫數字。
 * 條長＝秒數÷(門檻×2)，中間那條細線是門檻；比門檻快（要改）是紅色，否則綠色。量不到時整條灰。
 * 等模型中（pending）：條長照樣畫，顏色用中性的（不綠不紅）。
 */
function TempoBar({ rep, label, t, pending = false }: { rep: Pick<Rep, 'checks'>; label: string; t: T; pending?: boolean }) {
  const tempo = tempoOf(rep)
  const desc = tempo && !pending ? `${label} · ${tempo.fast ? t.tempoFast : t.tempoOk}` : label
  const state = !tempo ? 'none' : pending ? 'wait' : tempo.fast ? 'fast' : 'ok'
  return (
    <div data-tempo={state} role="img" aria-label={desc} title={desc} className="relative mt-1.5 h-1.5 rounded-full bg-current/10">
      {tempo && (
        <div
          className={`h-full rounded-full ${pending ? 'bg-current/40' : ''}`}
          style={{ width: `${Math.min(100, tempo.ratio * 50)}%`, background: pending ? undefined : tempo.fast ? '#ef4444' : '#22c55e' }}
        />
      )}
      <span aria-hidden className="absolute -top-0.5 -bottom-0.5 left-1/2 w-px bg-current/60" />
    </div>
  )
}

/**
 * 即時面板的一下：pending＝還在等決策模型（ROY-781 第 3a 階段）；checks＝套上模型看法的檢查（只有兩邊都說錯才算錯）。
 * 這一下還不在 verdicts 裡（useRepFeed 的狀態比 session 的重算晚一個畫面）時：會問模型就當 pending，不會就照規則。
 */
type RepView = { rep: Rep; pending: boolean; checks: CheckResult[]; verdict: RepVerdict | undefined }
function repViews(reps: Rep[], verdicts: readonly RepVerdict[], judging: boolean): RepView[] {
  return reps.map((rep, i) => {
    const v = verdicts[i]
    const pending = v ? v.pending : judging
    return { rep, pending, checks: pending ? rep.checks : applyModel(rep.checks, v?.model), verdict: v }
  })
}

/**
 * 小卡的 data-*（ROY-796，主腦在正式建置上量延遲用）：settled-at＝規則結算、judged-at＝這一下定案（顏色換上去）的時間
 * （都是 performance.now，毫秒），judge-source＝model｜rule-timeout｜rule-only。還在等模型時沒有 judged-at、judge-source。
 * peak-sent-at（第 2 個 PR）＝到位時送 peak 的時間；這一下沒送 peak（送整包、沒問模型）就沒有。
 */
const cardData = (v: RepView) => ({
  'peak-sent-at': v.verdict?.peakSentAt?.toFixed(1),
  'settled-at': v.verdict?.settledAt.toFixed(1),
  'judged-at': v.verdict?.judgedAt?.toFixed(1),
  'judge-source': v.verdict?.source ?? undefined,
})

/** 幅度的目標（ROY-796 C）：動作設定裡主角度最小、最大的門檻，例「目標：最小 < 60°、最大 > 150°」。 */
function rangeTarget(exercise: ExerciseId, t: T): string | null {
  const { min, max } = romTarget(exercise)
  const parts = [...min.map((c) => fill(t.targetMin, { op: c.op, limit: `${c.limit}°` })), ...max.map((c) => fill(t.targetMax, { op: c.op, limit: `${c.limit}°` }))]
  return parts.length ? fill(t.rangeTarget, { target: parts.join(t.checkSep) }) : null
}

/** 整組趨勢（ROY-796 C）：最近 3 下的趨勢句（和教練講的同一句模板）；不到 3 下、沒有趨勢各寫一句。 */
function TrendNote({ exercise, reps, profile, t, lang }: { exercise: ExerciseId; reps: Rep[]; profile: CoachProfile; t: T; lang: Lang }) {
  const kind = trendOf(exercise, reps.map((r) => repStats(exercise, r)))
  const text = kind ? trendLine(exercise, kind, profile, lang) : reps.length < TREND_REPS ? t.trendWait : t.trendNone
  return (
    <p data-testid="live-trend" data-trend={kind ?? 'none'} className={kind ? 'font-semibold' : 'opacity-70'}>
      {t.trendTitle}：{text}
    </p>
  )
}

/** 這一下要改的（ROY-796 C）：每一條寫錯在哪（規則名）、為什麼（cues.ts 的 why）、怎麼改（live 句）。 */
function FixNotes({ exercise, checks, t, tl, lang }: { exercise: ExerciseId; checks: CheckResult[]; t: T; tl: Record<string, string>; lang: Lang }) {
  const fixes = checks.filter((c) => c.outcome === 'fix')
  if (!fixes.length) return null
  return (
    <section data-testid="live-why" aria-label={t.fixTitle} className="mt-3 rounded-md border border-(--gc-fix)/40 px-3 py-2 text-sm">
      <h3 className="font-semibold">{t.fixTitle}</h3>
      {fixes.map((c) => (
        <dl key={c.id} data-rule={c.id} className="mt-1 grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5">
          <dt className="opacity-60">{t.fixWhat}</dt>
          <dd>{tl[`check_${c.id}`]}</dd>
          <dt className="opacity-60">{t.fixWhy}</dt>
          <dd>{WHY[exercise]?.[c.id]?.[lang] ?? '—'}</dd>
          <dt className="opacity-60">{t.fixHow}</dt>
          <dd>{liveLine(exercise, c.id, lang)}</dd>
        </dl>
      ))}
    </section>
  )
}

/**
 * 即時小卡：這一下的分數（每下 100、錯一項扣 5；看不清楚寫「?」）、每項色條、速度條。等模型中：中性樣式、不寫分數。
 * tempoLabel 是 null（這個動作沒有速度規則）就不畫速度條。
 */
function localCards(views: RepView[], tempoLabel: string | null, t: T): RepCard[] {
  const bar = (v: RepView, pending: boolean) => (tempoLabel == null ? undefined : <TempoBar rep={v} label={tempoLabel} t={t} pending={pending} />)
  return views.map((v, i) =>
    v.pending
      ? { n: i + 1, value: '…', segs: v.checks.map(() => 'wait' as const), extra: bar(v, true), data: cardData(v) }
      : { n: i + 1, value: liveRepScore(v) ?? '?', segs: v.checks.map((c) => c.outcome), extra: bar(v, false), data: cardData(v) },
  )
}

/** 一下的前半、後半叫什麼（細節的速度）：先上後下是舉起／下放；先下後上是下蹲／起身；扶牆挺身是靠向牆／推回。 */
function halfLabels(exercise: ExerciseId, t: T): [string, string] {
  if (exercise === 'wall_push_up') return [t.leanIn, t.pushAway]
  return EXERCISES[exercise].eccFirst ? [t.down, t.up] : [t.lift, t.lower]
}

/**
 * 「細節」最上面的狀態（ROY-796，Boss 12/14 07:33：Details 要看得到模型判斷中、MCP 呼叫狀態、速度）。只用前端已經有的資料：
 * - 判斷中：哪幾下還在等模型；沒在等寫「沒有在等模型」，這組不問模型（沒同意、404 過）寫「沒有問模型」。
 * - MCP 呼叫：這組問了幾下、模型回了幾下、沒回（逾時、出錯，照規則）幾下、還在等幾下（每一下問模型就是一次 MCP 呼叫）。
 * - 速度：最新那一下的上舉、下放（深蹲是下蹲、起身）各幾秒，規則引擎量的。
 */
function LiveStatus({ views, active, last, halves, t }: { views: RepView[]; active: boolean; last: Rep | undefined; halves: [string, string]; t: T }) {
  const pending = views.flatMap((v, i) => (v.pending ? [i + 1] : []))
  const asked = views.filter((v) => v.verdict?.waited)
  const ok = asked.filter((v) => v.verdict?.source === 'model').length
  const miss = asked.filter((v) => v.verdict?.source === 'rule-timeout').length
  const judging = pending.length ? fill(t.statusJudging, { n: pending.join(t.checkSep) }) : active ? t.statusIdle : t.statusOff
  const n = views.length
  return (
    <section data-testid="live-status" aria-label={t.statusTitle} className="mt-3 flex flex-col gap-1 rounded-md border border-current/10 px-3 py-2 text-sm">
      <p data-testid="live-status-judging" data-pending={pending.join(',') || undefined} className={pending.length ? 'font-semibold text-(--gc-accent)' : 'opacity-70'}>
        {judging}
      </p>
      {/* 即時判斷是瀏覽器算的，角度比後端鈍 2–3°，靠近門檻的那一下可能和報告不一樣（ROY-785 PR5b）：中性說明，不放大、不用警告色 */}
      <p data-testid="live-status-final" className="text-xs opacity-60">
        {t.statusFinal}
      </p>
      <p data-testid="live-status-mcp" className="opacity-80">
        {asked.length ? fill(t.statusMcp, { asked: asked.length, ok, miss, wait: asked.length - ok - miss }) : t.statusMcpNone}
      </p>
      <p data-testid="live-status-tempo" className="font-num tabular-nums opacity-80">
        {last
          ? fill(t.statusTempo, { n, a: halves[0], as: (last.top - last.start).toFixed(1), b: halves[1], bs: (last.end - last.top).toFixed(1) })
          : t.statusTempoNone}
      </p>
    </section>
  )
}

/**
 * 右側面板：Coach G（寬螢幕放最上面；手機浮在影片左下角，由頁面放）→ 分數 → 每下小卡 → 細節（狀態、大角度、階段、①②③、曲線、這一下）。
 * 讓人一眼知道看哪裡：所有回饋只從 Coach G 的對話框講，其他的數字都放在「細節」。細節一進來就打開（ROY-796），可以收起來。
 * - 做的時候：分數是到目前為止每一下的平均（每下 100、錯一項扣 5，看不清楚的那下不算，`./score`）；小卡是每一下的分數和速度條。
 *   畫面上不寫「未查核」這類標籤（12/13 Boss 定案）。
 * - 這組做完、AI 教練查核的報告回來（鏡頭：次數歸零；範例片：播完；按了結束）：分數換成查核後的分數（和總結頁同一個函式），
 *   小卡換成報告每一下的結果。教練泡泡只講一句總結，完整清單在報告頁。下一組開始動，就回到即時的分數和小卡。
 * - 每一下問決策模型（ROY-781 第 3a 階段）：verdicts 是每一下的模型結果。等模型中的那一下小卡用中性樣式、不算進分數；
 *   回來後每一項照 applyModel（只有兩邊都說錯才算錯）。「細節」最上面放這組的 AI 流程紀錄連結（logHref，拿過 200 才有）；
 *   這組還沒拿過 200 時放上一組的，寫明「上一組」（logPrev，ROY-793）。
 */
export function LivePanel(props: {
  exercise: ExerciseId
  name?: string
  snap: SessionSnapshot
  coach: CoachState
  consent: ReactNode
  setOver?: boolean
  coachG?: ReactNode
  verdicts?: readonly RepVerdict[]
  /** 這一下結算時會問模型（verdicts 還沒跟上時當 pending） */
  judging?: boolean
  /** AI 流程紀錄（/agent-log/web-<set_key>）；這組、上一組都沒拿過 200 是 null */
  logHref?: string | null
  /** 連結是上一組的（這組還沒拿過 200）：寫「上一組」 */
  logPrev?: boolean
  /** 教練參考的 Profile（ROY-796 C）：趨勢句用溫和或直接的版本、有傷病寫「不舒服就停」；不給＝新手、無傷病 */
  profile?: CoachProfile
}) {
  const { exercise, snap, coach, consent } = props
  const t = useStrings(strings)
  const tl = useStrings(liveStrings)
  const lang = useLang()
  const newTab = useLiveNewTab()
  const profile = props.profile ?? DEFAULT_PROFILE
  const cfg = EXERCISES[exercise]
  const a = snap.analysis
  const reps = a?.reps ?? []
  const views = repViews(reps, props.verdicts ?? [], props.judging ?? false)
  const judged = views.filter((v) => !v.pending)
  const last = reps.at(-1)
  const lastView = views.at(-1)
  const angleNow = a?.angle.at(-1) ?? null
  const phase = a?.phase ? tl[`phase_${a.phase}`] : undefined
  const liveScore = liveSetScore(judged)
  const score = liveScore ?? '—'
  const report = coach.phase === 'done' ? coach.report : null
  const final = report && (reps.length === 0 || props.setOver) ? report : null
  // 查核後的分數：和總結頁同一個函式（lib/coach/summary 的 reportScore），兩頁的大數字一樣
  const verifiedScore = final ? reportScore(final) : null
  const tempoLabel = cfg.eccFirst ? t.tempoDown : t.tempo
  // 沒有「慢慢放」這類速度規則的動作（徒手三個，ROY-785 PR4）不畫速度條、不寫它的圖例
  const hasTempo = cfg.checks.some((c) => c.metric === 'eccentric_sec')
  const halves = halfLabels(exercise, t)

  // AngleCurve 照陣列本身快取：每次重算都給新陣列
  const points = useMemo(() => snap.times.map((tt, i) => ({ t: tt, v: a?.angle[i] ?? null })), [snap.times, a])
  const bands: CurveBand[] = views.map((v, i) => ({ n: i + 1, a: v.rep.start, b: v.rep.end, tone: v.pending ? undefined : v.checks.some((c) => c.outcome === 'fix') ? 'fix' : 'ok' }))
  const t1 = Math.max(20, snap.now)
  const range = last ? points.filter((p) => p.v !== null && p.t >= last.start && p.t <= last.end).map((p) => p.v!) : []

  return (
    <Panel className="lg:h-full">
      {props.coachG}
      {consent}
      <div data-testid="live-score" data-source={final ? 'verified' : 'local'} data-score={final ? (verifiedScore ?? '') : (liveScore ?? '')}>
        {final ? (
          <LiveScoreHeader
            title={props.name ?? t[`ex_${exercise}`]}
            sub={fill(t.subVerified, { n: final.sections.overview.reps_counted })}
            score={verifiedScore ?? '—'}
            unit={verifiedScore === null ? undefined : t.scoreUnit}
            label={t.scoreVerified}
          />
        ) : (
          <LiveScoreHeader title={props.name ?? t[`ex_${exercise}`]} sub={fill(t.sub, { n: reps.length })} score={score} />
        )}
        {/* 幀率太低（例：沒有 GPU 的瀏覽器只有 4–5 fps）會漏數：即時次數旁邊直接提示，不用打開齒輪選單（驗收第 7 項） */}
        {!final && isLowFps(snap) && (
          <p data-testid="live-low-fps-note" role="status" className="mt-2 flex items-center gap-1.5 text-sm text-(--gc-fix)">
            <TriangleAlert aria-hidden className="size-4 shrink-0" /> {t.lowFps}
          </p>
        )}
      </div>
      <div data-testid="live-reps" data-source={final ? 'verified' : 'local'}>
        <SectionTitle right={final ? t.repsVerified : reps.length && hasTempo ? fill(t.tempoLegend, { tempo: tempoLabel }) : undefined}>{t.reps}</SectionTitle>
        {/* 兩種小卡用不同的 key：換成查核結果時重新掛一個列，從第 1 下開始看，不沿用即時列捲到最後的位置 */}
        {final ? (
          <RepStrip key="verified" reps={verifiedCards(final, t, lang)} />
        ) : (
          <RepStrip key="local" reps={localCards(views, hasTempo ? tempoLabel : null, t)} current={reps.length || undefined} />
        )}
      </div>
      {/* 細節一進來就打開（ROY-796：收起來時 Boss 看不到旁邊的數據）。收起來只記在這一頁，下次進即時頁又是打開的 */}
      <Details defaultOpen testId="live-details">
        <LiveStatus views={views} active={props.judging ?? false} last={last} halves={halves} t={t} />
        <div className="mt-2 flex flex-col gap-1 px-3 text-sm">
          <TrendNote exercise={exercise} reps={reps} profile={profile} t={t} lang={lang} />
          {profile.injured && (
            <p data-testid="live-care" className="text-(--gc-fix)">
              {t.careNote}
            </p>
          )}
        </div>
        {props.logHref && (
          <p className="mt-3">
            {/* 即時頁上新分頁開（和導覽列同一套，ROY-796 審查）：同分頁切過去，這組做到一半的就丟了 */}
            <Link
              to={props.logHref}
              {...newTab}
              data-testid="live-agent-log"
              data-set={props.logPrev ? 'previous' : 'current'}
              className="text-sm font-semibold text-(--gc-accent) hover:underline"
            >
              {props.logPrev ? t.agentLogPrev : t.agentLog}
            </Link>
          </p>
        )}
        <BigAngle value={angleNow} label={t[`angle_${exercise}`]} phase={phase} />
        <Phases names={cfg.phases.map((p) => tl[`phase_${p}`])} active={phase} />
        <LiveReadout
          items={[
            { n: 1, label: t[`angle_${exercise}`], value: deg(angleNow) },
            { n: 2, label: tl[`stability_${cfg.stability}`], value: deg(a?.stability.at(-1)) },
            { n: 3, label: t.speed, value: a?.speed.at(-1) == null ? null : `${Math.round(a.speed.at(-1)!)}°/s` },
          ]}
        />
        <SectionTitle right={t.last20}>{t.curve}</SectionTitle>
        <AngleCurve points={points} bands={bands} t={snap.now} t0={t1 - 20} t1={t1} height={110} />
        {last && lastView && (
          <>
            <SectionTitle>{fill(t.repTitle, { n: reps.length })}</SectionTitle>
            <NumberGrid
              items={[
                { label: t.range, value: range.length ? `${Math.round(Math.min(...range))}°→${Math.round(Math.max(...range))}°` : '—' },
                { label: halves[0], value: `${(last.top - last.start).toFixed(1)} s` },
                { label: halves[1], value: `${(last.end - last.top).toFixed(1)} s` },
              ]}
            />
            {/* 幅度的目標、左右（ROY-796 C）：細節可以寫數字；左右只有雙手一起做的動作才寫，量不到寫要正面拍 */}
            {rangeTarget(exercise, t) && (
              <p data-testid="live-rep-range" className="mt-1 text-xs opacity-70">
                {rangeTarget(exercise, t)}
              </p>
            )}
            {cfg.bilateral && (
              <p data-testid="live-rep-sym" data-even={last.sym ? String(last.sym.diff < UNEVEN_DEG) : undefined} className="mt-1 text-sm">
                <span className="opacity-60">{t.sym}：</span>
                {last.sym ? fill(t.symDiff, { diff: Math.round(last.sym.diff), state: last.sym.diff < UNEVEN_DEG ? t.symEven : t.symUneven }) : t.symNone}
              </p>
            )}
            {!lastView.pending && <FixNotes exercise={exercise} checks={lastView.checks} t={t} tl={tl} lang={lang} />}
            <div className="mt-3">
              <CheckList
                items={lastView.checks.map((c) => ({
                  key: c.id,
                  label: tl[`check_${c.id}`],
                  value: c.value == null ? undefined : checkValue(c, c.value),
                  status: lastView.pending ? 'wait' : c.outcome,
                  note: fill(t.limit, { op: c.op, limit: checkValue(c, c.limit) }),
                }))}
              />
            </div>
          </>
        )}
      </Details>
    </Panel>
  )
}
