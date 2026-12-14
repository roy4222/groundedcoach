/**
 * 每一下的數據和整組的趨勢（ROY-796 第 2 個 PR，C）：純函式，不碰 React。數據都是瀏覽器規則引擎量的
 * （下放秒數、上臂／身體晃動、幅度、左右差）；句子是 cues.ts 的固定模板（不讓 AI 現寫），泡泡裡不寫秒數和角度。
 * - 趨勢只看最近 3 下（TREND_REPS），三種都要「每一下都比上一下更明顯」而且差得夠多，雜訊不算：
 *   - faster：下放（深蹲是下蹲）秒數連續變短，每次至少短 0.1 秒、也至少短 10%，而且最後一下已經不到門檻的兩倍；
 *   - swing：借力的量（上臂晃動、身體晃動，任一條）連續變大，每次至少多門檻的 10%（至少 2°），最後一下到門檻的六成以上；
 *   - shrink：幅度（整下主角度最大−最小）連續變小，每次至少少 5°、三下合計至少少 12°；
 *   - uneven：雙手一起做的動作，最近 2 下左右差都在 15° 以上（量不到就不講）。
 *   同時有好幾種時先講借力（最容易受傷），再來是越做越快、幅度、左右。
 * - Profile：新手（沒填背景、讀不到也算）用溫和的句子（gentle），中階以上用直接的（firm）；有傷病的提醒「不舒服就停」在 live.ts。
 */
import type { Lang } from './cues'
import { TRENDS } from './cues'
import { trendClipKey } from './cueVoice'
import { EXERCISES } from '@/lib/live/exercises'
import type { CheckId, CheckSpec, ExerciseId, Rep } from '@/lib/live/types'

export type Level = 'beginner' | 'intermediate' | 'advanced'
/** 教練參考的 Profile：程度、有沒有傷病（`/api/users/{id}/profile` 的 level、injuries）。 */
export type CoachProfile = { level: Level; injured: boolean }
/** 讀不到、還沒填背景：和後端「還沒填背景」的預設一樣（新手、無傷病）。 */
export const DEFAULT_PROFILE: CoachProfile = { level: 'beginner', injured: false }

export function coachProfile(p: { level: Level; injuries: readonly unknown[] } | null | undefined): CoachProfile {
  return p ? { level: p.level, injured: p.injuries.length > 0 } : DEFAULT_PROFILE
}

export type TrendKind = 'faster' | 'swing' | 'shrink' | 'uneven'
export const TREND_REPS = 3
export const UNEVEN_DEG = 15

/** 一下的數據（趨勢用）：下放秒數、借力的量（檢查 id → 值）、幅度（°）、左右不平均（量不到是 null）。 */
export type RepStats = { lower: number | null; swing: Partial<Record<CheckId, number>>; range: number | null; uneven: boolean | null }

/** 下放（深蹲是下蹲）秒數的那條檢查。 */
const eccentricSpec = (exercise: ExerciseId) => EXERCISES[exercise].checks.find((c) => c.metric === 'eccentric_sec')
/** 借力的量：上臂晃動、身體晃動那幾條檢查（深蹲的上身前傾不算借力）。 */
const swingSpecs = (exercise: ExerciseId) => EXERCISES[exercise].checks.filter((c) => c.metric === 'upper_arm_swing' || c.metric === 'trunk_sway')

export function repStats(exercise: ExerciseId, rep: Pick<Rep, 'start' | 'top' | 'end' | 'checks' | 'rom' | 'sym'>): RepStats {
  const ecc = rep.checks.find((c) => c.metric === 'eccentric_sec')
  const lower = ecc ? ecc.value : EXERCISES[exercise].eccFirst ? rep.top - rep.start : rep.end - rep.top
  const swing: Partial<Record<CheckId, number>> = {}
  for (const spec of swingSpecs(exercise)) {
    const v = rep.checks.find((c) => c.id === spec.id)?.value
    if (v != null) swing[spec.id] = v
  }
  return { lower, swing, range: rep.rom ? rep.rom.max - rep.rom.min : null, uneven: rep.sym ? rep.sym.diff >= UNEVEN_DEG : null }
}

/** xs 每一個都比前一個大 step 以上（step 可以照前一個算）。 */
const rising = (xs: number[], step: (prev: number) => number) => xs.every((x, i) => i === 0 || x - xs[i - 1] >= step(xs[i - 1]))

/** 最近 3 下的趨勢；還不到 3 下、沒有明顯的趨勢回 null。 */
export function trendOf(exercise: ExerciseId, history: readonly RepStats[]): TrendKind | null {
  if (history.length < TREND_REPS) return null
  const last = history.slice(-TREND_REPS)
  const series = <T>(f: (s: RepStats) => T | null | undefined) => {
    const xs = last.map(f)
    return xs.every((x) => x != null) ? (xs as T[]) : null
  }
  for (const spec of swingSpecs(exercise)) {
    const xs = series((s) => s.swing[spec.id])
    if (xs && rising(xs, () => Math.max(2, spec.limit * 0.1)) && xs.at(-1)! >= spec.limit * 0.6) return 'swing'
  }
  const ecc = eccentricSpec(exercise)
  const lows = series((s) => s.lower)
  if (lows && ecc && rising(lows.map((x) => -x), (prev) => Math.max(0.1, -prev * 0.1)) && lows.at(-1)! < ecc.limit * 2) return 'faster'
  const ranges = series((s) => s.range)
  if (ranges && rising(ranges.map((x) => -x), () => 5) && ranges[0] - ranges.at(-1)! >= 12) return 'shrink'
  if (EXERCISES[exercise].bilateral && history.slice(-2).every((s) => s.uneven === true)) return 'uneven'
  return null
}

/** 趨勢句的 key（cues.ts 的 TRENDS、語音檔名）：深蹲的「越做越快」另一句。 */
const trendKey = (exercise: ExerciseId, kind: TrendKind) => (kind === 'faster' && EXERCISES[exercise].eccFirst ? 'faster_squat' : kind)
const toneOf = (profile: CoachProfile) => (profile.level === 'beginner' ? 'gentle' : 'firm')

export function trendLine(exercise: ExerciseId, kind: TrendKind, profile: CoachProfile, lang: Lang): string {
  return TRENDS[trendKey(exercise, kind)][toneOf(profile)][lang]
}

/** 趨勢句的語音名字（public/audio/cue/<lang>/ 底下去掉 .mp3，cueVoice.ts）：同一句不同動作共用一個檔。 */
export function trendVoice(exercise: ExerciseId, kind: TrendKind, profile: CoachProfile): string {
  return trendClipKey(trendKey(exercise, kind), toneOf(profile))
}

/** 幅度的目標（細節用）：動作設定裡主角度最小（min_angle）、最大（max_angle）的檢查。 */
export function romTarget(exercise: ExerciseId): { min: CheckSpec[]; max: CheckSpec[] } {
  const checks = EXERCISES[exercise].checks
  return { min: checks.filter((c) => c.metric === 'min_angle'), max: checks.filter((c) => c.metric === 'max_angle') }
}
