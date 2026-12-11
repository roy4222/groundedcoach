import { useStrings } from '@/lib/i18n'
import { alignToUser, cameraFor, userKeypoints, type AlignReason } from '@/lib/overlay/align'
import { drawSkeleton, type SkeletonStyle } from '@/lib/overlay/draw'
import { projectPose, type Pose2d } from '@/lib/overlay/project'
import { timeToPhase } from '@/lib/overlay/time'
import { type Motion, parseMotion } from '@/preview/motion-format'
import { poseToJointPositions } from '@/preview/pose'
import { MIN_SCORE, repAt, type OverlayFrame, type Viewport } from '../frames'
import type { LayerCaptionProps, LayerDef, LayerEnv } from './index'
import strings from './ghost.strings'

/** motions/<id>.json 的原文（每個小於 5 KB），照 session 的 exercise 挑。 */
const MOTION_FILES = import.meta.glob<string>('@motions/*.json', { eager: true, query: '?raw', import: 'default' })
const motions = new Map<string, Motion | null>()

/** 這個動作的動作檔；沒有或格式不對都是 null（格式由 src/preview 的測試把關）。 */
export function motionFor(exercise: string): Motion | null {
  if (!motions.has(exercise)) {
    const raw = Object.entries(MOTION_FILES).find(([path]) => path.endsWith(`/${exercise}.json`))?.[1]
    let motion: Motion | null = null
    try {
      motion = raw ? parseMotion(raw) : null
    } catch {
      motion = null
    }
    motions.set(exercise, motion)
  }
  return motions.get(exercise) ?? null
}

export type GhostReason = 'no_motion' | 'view_unknown' | AlignReason
export type GhostResult = { ok: true; points: Pose2d; phase: number } | { ok: false; reason: GhostReason; joints: string[] }

/**
 * 時間 t 的標準姿勢（畫布 CSS px）：動作檔 → 這一下的進度 → 依這一下的視角投影 → 對到本人的髖與軀幹。
 * 對不起來時回原因，不硬畫。時間用分析畫面的播放頭（env.t），不另外對時。
 */
export function ghostAt(env: LayerEnv, frame: OverlayFrame, vp: Viewport): GhostResult {
  const { session, series } = env.data
  const motion = motionFor(session.exercise)
  if (!motion) return { ok: false, reason: 'no_motion', joints: [] }
  const view = repAt(session.reps, env.t)?.view ?? session.summary.dominant_view
  if (view === 'unknown') return { ok: false, reason: 'view_unknown', joints: [] }
  const rep = series ? repAt(series.reps, env.t) : null
  const phase = rep ? timeToPhase(env.t, rep) : 0
  const user = userKeypoints(frame.kp, frame.keypoint_names, vp, frame.in_frame)
  const ghost = projectPose(poseToJointPositions(motion, phase), cameraFor(view, user, MIN_SCORE))
  const r = alignToUser(ghost, user, { minScore: MIN_SCORE, allowOneSide: view === 'side' })
  return r.ok ? { ok: true, points: r.points, phase } : { ok: false, reason: r.reason, joints: r.joints }
}

/** 半透明橘色，畫在本人骨架（青綠）底下。 */
export const GHOST_STYLE: SkeletonStyle = { color: '#fb923c', width: 6, alpha: 0.6, outline: 'rgba(0,0,0,0.45)', joint: 3.5 }

const fill = (s: string, vars: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => vars[k] ?? '')

/** 圖層打開時影片上方的說明：示意不當判斷依據、動作檔出處；這一幀沒畫時說為什麼。 */
function GhostCaption({ env, frame, viewport }: LayerCaptionProps) {
  const t = useStrings(strings)
  const motion = motionFor(env.data.session.exercise)
  // 沒有逐幀資料時影片區另有提示；但這個動作根本沒有動作檔的話，這裡也要講
  const result: GhostResult | null =
    frame && viewport ? ghostAt(env, frame, viewport) : motion ? null : { ok: false, reason: 'no_motion', joints: [] }
  const reason = result && !result.ok ? result : null
  const joints = reason?.joints.map((j) => t[j as keyof typeof t] ?? j).join(t.and) ?? ''
  return (
    <div data-testid="ghost-caption" className="flex flex-col gap-0.5">
      <p>
        <span aria-hidden className="mr-1 inline-block size-2 rounded-full bg-[#fb923c] align-middle" />
        {t.disclaimer}{' '}
        {motion && (
          <span data-testid="ghost-source">
            {fill(t.source, { name: motion.name[env.lang] })}{' '}
            <a href={motion.source.url} target="_blank" rel="noreferrer" className="underline">
              {new URL(motion.source.url).hostname}
            </a>{' '}
            {fill(t.readAt, { date: motion.source.read_at })}
          </span>
        )}
      </p>
      {reason && (
        // 不用 role="status"：播放中每幀都可能變，報讀器會一直念
        <p data-testid="ghost-reason" data-reason={reason.reason} className="font-semibold text-orange-200">
          {fill(t[`reason_${reason.reason}`], { joints })}
        </p>
      )}
    </div>
  )
}

/** 標準姿勢：動作檔的標準動作半透明疊在本人身上（預設關）。示意，不當判斷依據。 */
export default {
  id: 'ghost',
  order: 5,
  defaultOn: false,
  label: { en: strings.en.label, zh: strings.zh.label },
  draw(ctx, frame, vp, env) {
    const g = ghostAt(env, frame, vp)
    return g.ok ? drawSkeleton(ctx, g.points, GHOST_STYLE) : {}
  },
  Caption: GhostCaption,
} satisfies LayerDef
