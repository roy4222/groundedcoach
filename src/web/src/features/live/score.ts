/**
 * 即時頁的分數（ROY-781，12/13 Boss 定案）：算法在共用的 `@/lib/coach/score`（和總結頁同一套），這裡只把前端規則的一下換成它要的輸入。
 * 每一下滿分 100、錯一項扣 5；整組是到目前為止每一下的平均；每項都看不清楚的那一下不算進平均。
 * 規則引擎自己的 `Rep.score`（扣 15、最低 40）即時頁不再用。
 */
import { repScore, setScore } from '@/lib/coach/score'
import type { Rep } from '@/lib/live/types'

/** 這一下的分數；每項都看不清楚是 null。 */
export const liveRepScore = (rep: Pick<Rep, 'checks'>): number | null => repScore(rep.checks.map((c) => c.outcome))

/** 到目前為止每一下的平均（四捨五入）；還沒有算得出分數的下是 null。 */
export const liveSetScore = (reps: readonly Pick<Rep, 'checks'>[]): number | null => setScore(reps.map(liveRepScore))
