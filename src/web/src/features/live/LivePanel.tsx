import { TriangleAlert } from 'lucide-react'
import { useMemo, type ReactNode } from 'react'
import { Link } from 'react-router'
import { PATHS, toPath } from '@/app/paths'
import { AngleCurve, type CurveBand } from '@/components/hud/AngleCurve'
import { BigAngle, CheckList, Details, LiveReadout, NUM, NumberGrid, Panel, Phases, SectionTitle } from '@/components/hud/blocks'
import { CoachColumn, type CoachLine } from '@/components/hud/CoachColumn'
import { RepStrip, type RepCard } from '@/components/hud/RepStrip'
import { coachLines, passRate, repVerdicts } from '@/lib/coach/lines'
import { stageLabel } from '@/lib/coach/zh'
import { useLang, useStrings, type Lang } from '@/lib/i18n'
import { EXERCISES } from '@/lib/live/exercises'
import liveStrings from '@/lib/live/strings'
import type { CheckResult, ExerciseId, Rep } from '@/lib/live/types'
import type { SessionSnapshot } from './session'
import { isLowFps } from './stats'
import strings, { fill } from './strings'
import type { CoachState } from './useCoach'

type T = Record<keyof typeof strings.en, string>
type TL = Record<keyof typeof liveStrings.en, string>

const deg = (v: number | null | undefined) => (v == null ? null : `${Math.round(v)}°`)
const checkValue = (c: Pick<CheckResult, 'metric'>, v: number) => (c.metric === 'eccentric_sec' ? `${v.toFixed(1)} s` : `${Math.round(v)}°`)

/** 送 AI 教練的狀態（上傳、查核中、失敗、沒送）；查核結果本身由 coachLines 列。 */
function statusLines(c: CoachState, t: T, lang: Lang): CoachLine[] {
  const line = (tone: CoachLine['tone'], tag: string, text: string): CoachLine[] => [{ key: 'status', tone, tag, text }]
  switch (c.phase) {
    case 'uploading':
      return line('info', t.tagChecking, fill(t.uploading, { n: c.reps, pct: Math.round(c.progress * 100) }))
    case 'running': {
      const st = c.job?.stages.find((s) => s.state === 'running')
      if (!st) return line('info', t.tagChecking, !c.job || c.job.state === 'queued' ? t.queued : t.working)
      // 步驟名照步驟 id 對中文表（後端多半只給英文，P0-4）
      const step = stageLabel(st, lang)
      return line('info', t.tagChecking, st.progress ? fill(t.stepProgress, { step, ...st.progress }) : fill(t.step, { step }))
    }
    case 'failed':
      return line('fix', t.tagFailed, c.message)
    case 'declined':
      return line('info', t.tagSet, fill(t.declinedSet, { n: c.reps }))
    case 'done':
      return c.report ? [] : line('fix', t.tagSet, c.problem === 'broken' ? t.broken : t.missing)
    default:
      return []
  }
}

/** 前端規則每下一句（最新的在前，最多 3 下）；沒經過查核，所以不帶 verdict。 */
function localLines(reps: Rep[], t: T, tl: TL): CoachLine[] {
  return reps
    .map((r, i) => ({ r, n: i + 1 }))
    .slice(-3)
    .reverse()
    .map(({ r, n }) => {
      const fixes = r.checks.filter((c) => c.outcome === 'fix')
      const tag = fill(t.repTitle, { n })
      if (fixes.length) {
        const first = fixes[0]
        const basis = fill(t.localBasis, { check: tl[`check_${first.id}`], value: checkValue(first, first.value!), limit: fill(t.limit, { op: first.op, limit: checkValue(first, first.limit) }) })
        return { key: `rep${n}`, tone: 'fix', tag, text: fill(t.localFix, { checks: fixes.map((c) => tl[`check_${c.id}`]).join(t.checkSep) }), basis }
      }
      const seen = r.checks.some((c) => c.outcome === 'ok')
      return { key: `rep${n}`, tone: seen ? 'ok' : 'info', tag, text: seen ? t.localOk : t.localUnseen }
    })
}

/**
 * 即時頁的分數標頭（驗收第 5 項：手機和查核後的寬螢幕，「啞鈴二頭彎舉」被右邊的分數擠成「啞鈴二頭彎／舉」）。
 * 和共用的 ScoreHeader 一樣是左邊動作名、右邊 56 px 分數，差在：
 * - 分數下面的說明（例：「檢查通過率（AI 教練查核）」，比分數寬很多）移到第二列和「這組 N 下」同一列，不再佔標題那一列的寬度。
 * - 動作名不在字中間斷行（keep-all）；和分數放不下同一列時，分數換到下一列。英文名照空白換行。
 *   名稱長到自己一列都放不下（很窄的螢幕）才在字中間斷，不超出面板。
 * - 動作名 40 px，螢幕窄於 400 px 時跟著縮（最小 30 px），常見的手機寬度六個字和分數放得下同一列。
 * 報告頁的標頭還是用共用的 ScoreHeader（報告頁不在這張卡的範圍）。
 */
function LiveScoreHeader({ title, sub, score, unit, label }: { title: string; sub: string; score: ReactNode; unit?: string; label: string }) {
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
        <p className="ml-auto text-right text-xs opacity-50">{label}</p>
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
 * 右側面板：分數 → AI 教練（查核過的建議或每下提示）→ 每下小卡 → 大角度與階段 → ①②③ → 曲線 → 細節。
 * 分數和小卡分兩種來源，標示要看得出來（P0-3：前端規則每下 100、報告卻標要改，不能讓 100 看起來像最後判定）：
 * - 前端規則（瀏覽器裡算的）：分數寫「即時估計（未查核）」，小卡上面寫「前端規則估計，未查核」。
 * - AI 教練查核過的報告回來、這組還沒開始下一下（鏡頭：次數歸零；範例片：播完一輪）：分數換成報告的檢查通過率，
 *   小卡換成報告每一下的結果，上面寫「以 AI 教練查核為準」。下一組開始動，就回到前端規則的即時估計。
 */
export function LivePanel(props: { exercise: ExerciseId; name?: string; snap: SessionSnapshot; coach: CoachState; consent: ReactNode; lapDone?: boolean }) {
  const { exercise, snap, coach, consent } = props
  const t = useStrings(strings)
  const tl = useStrings(liveStrings)
  const lang = useLang()
  const cfg = EXERCISES[exercise]
  const a = snap.analysis
  const reps = a?.reps ?? []
  const last = reps.at(-1)
  const angleNow = a?.angle.at(-1) ?? null
  const phase = a?.phase ? tl[`phase_${a.phase}`] : undefined
  const score = reps.length ? Math.round(reps.reduce((s, r) => s + r.score, 0) / reps.length) : '—'
  const report = coach.phase === 'done' ? coach.report : null
  const final = report && (reps.length === 0 || props.lapDone) ? report : null
  const rate = final ? passRate(final) : null

  const verified = useMemo(() => (coach.phase === 'done' && coach.report ? coachLines(coach.report, lang) : []), [coach, lang])
  const lines = [...statusLines(coach, t, lang), ...(verified.length ? verified : localLines(reps, t, tl))]
  // AngleCurve 照陣列本身快取：每次重算都給新陣列
  const points = useMemo(() => snap.times.map((tt, i) => ({ t: tt, v: a?.angle[i] ?? null })), [snap.times, a])
  const bands: CurveBand[] = reps.map((r, i) => ({ n: i + 1, a: r.start, b: r.end, tone: r.checks.some((c) => c.outcome === 'fix') ? 'fix' : 'ok' }))
  const t1 = Math.max(20, snap.now)
  const range = last ? points.filter((p) => p.v !== null && p.t >= last.start && p.t <= last.end).map((p) => p.v!) : []

  return (
    <Panel className="lg:h-full">
      {consent}
      <div data-testid="live-score" data-source={final ? 'verified' : 'local'}>
        {final ? (
          <LiveScoreHeader
            title={props.name ?? t[`ex_${exercise}`]}
            sub={fill(t.subVerified, { n: final.sections.overview.reps_counted })}
            score={rate === null ? '—' : Math.round(rate * 100)}
            unit={rate === null ? undefined : '%'}
            label={t.scoreVerified}
          />
        ) : (
          <LiveScoreHeader title={props.name ?? t[`ex_${exercise}`]} sub={fill(t.sub, { n: reps.length })} score={score} label={t.scoreLabel} />
        )}
        {/* 幀率太低（例：沒有 GPU 的瀏覽器只有 4–5 fps）會漏數：即時次數旁邊直接提示，不用打開齒輪選單（驗收第 7 項） */}
        {!final && isLowFps(snap) && (
          <p data-testid="live-low-fps-note" role="status" className="mt-2 flex items-center gap-1.5 text-sm text-(--gc-fix)">
            <TriangleAlert aria-hidden className="size-4 shrink-0" /> {t.lowFps}
          </p>
        )}
      </div>
      <div data-testid="live-coach" data-state={coach.phase}>
        <CoachColumn lines={lines} right={verified.length ? t.rightVerified : t.rightLocal} />
        {coach.phase === 'done' && (
          <Link to={toPath(PATHS.report, { sessionId: coach.sessionId })} className="mt-2 inline-block text-sm text-(--gc-accent) hover:underline">
            {t.fullReport}
          </Link>
        )}
      </div>
      <div data-testid="live-reps" data-source={final ? 'verified' : 'local'}>
        <SectionTitle right={final ? t.repsVerified : t.repsLocal}>{t.reps}</SectionTitle>
        {/* 兩種小卡用不同的 key：換成查核結果時重新掛一個列，從第 1 下開始看，不沿用即時列捲到最後的位置 */}
        {final ? (
          <RepStrip key="verified" reps={verifiedCards(final, t, lang)} />
        ) : (
          <RepStrip key="local" reps={reps.map((r, i) => ({ n: i + 1, value: r.score, segs: r.checks.map((c) => c.outcome) }))} current={reps.length || undefined} />
        )}
      </div>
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
      {last && (
        <Details>
          <SectionTitle>{fill(t.repTitle, { n: reps.length })}</SectionTitle>
          <NumberGrid
            items={[
              { label: t.range, value: range.length ? `${Math.round(Math.min(...range))}°→${Math.round(Math.max(...range))}°` : '—' },
              { label: cfg.eccFirst ? t.down : t.lift, value: `${(last.top - last.start).toFixed(1)} s` },
              { label: cfg.eccFirst ? t.up : t.lower, value: `${(last.end - last.top).toFixed(1)} s` },
            ]}
          />
          <div className="mt-3">
            <CheckList
              items={last.checks.map((c) => ({
                key: c.id,
                label: tl[`check_${c.id}`],
                value: c.value == null ? undefined : checkValue(c, c.value),
                status: c.outcome,
                note: fill(t.limit, { op: c.op, limit: checkValue(c, c.limit) }),
              }))}
            />
          </div>
        </Details>
      )}
    </Panel>
  )
}
