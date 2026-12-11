import { useEffect, useRef, useState } from 'react'
import { KEYPOINT_NAMES } from '@contracts/common'
import type { LiveEvent } from '@contracts/live'
import { useStrings } from '@/lib/i18n'
import { alignToUser, drawSkeleton, projectPose } from '@/lib/overlay'
import { parseMotion, type Motion } from '@/preview/motion-format'
import { poseToJointPositions } from '@/preview/pose'
import strings from './ghost.strings'

/**
 * 即時畫面的標準姿勢疊圖（D8d1 的 overlays 外掛點）：本人骨架＋半透明的標準骨架，標準骨架照動作檔的節奏循環。
 * 計算用 D8e2（lib/overlay）的 projectPose、alignToUser、drawSkeleton；本人的點來自 C1f 的 keypoints 事件。
 * 沒收到 keypoints、或對不齊（髖、肩沒入鏡）的時候不畫。疊圖只是示意，不當判斷依據。
 */

/** D8d1 overlays 外掛點給的 props。D8d1 合併前照票面先定，合併後改 import 它的型別。 */
export type OverlayProps = { subscribe(listener: (e: LiveEvent) => void): () => void }

type Kp = Extract<LiveEvent, { type: 'keypoints' }>

/** 手機上每秒最多畫幾次：省 CPU 給相機和傳輸。 */
const MAX_FPS = 30
/** keypoints 超過這麼久沒更新（人走出畫面、斷線）就不畫，免得畫面上留著舊姿勢。 */
const STALE_MS = 1000
/** 本人的點信心低於這個不畫。 */
const MIN_SCORE = 0.3
/** 肩寬比軀幹長小於這個，當成側面拍。 */
const SIDE_RATIO = 0.35
const USER_STYLE = { color: '#ffffff', width: 3, alpha: 0.9 }
const GHOST_STYLE = { color: '#38bdf8', width: 6, alpha: 0.45 }

const MOTION_FILES = import.meta.glob<string>('@motions/*.json', { query: '?raw', import: 'default' })

async function loadMotion(exercise: string): Promise<Motion | null> {
  const file = Object.entries(MOTION_FILES).find(([path]) => path.endsWith(`/${exercise}.json`))
  return file ? parseMotion(await file[1]()) : null
}

/** C1f 的 [y, x, score] 換成有名字的點（畫面相對座標）；信心低的略過。 */
function userPoints(kp: Kp['kp']) {
  const points: Record<string, { x: number; y: number }> = {}
  kp.forEach(([y, x, score], i) => {
    if (score >= MIN_SCORE) points[KEYPOINT_NAMES[i]!] = { x, y }
  })
  return points
}

function viewOf(kp: Kp['kp']): 'side' | 'front' {
  const [ls, rs, lh] = [kp[5]!, kp[6]!, kp[11]!]
  const torso = Math.hypot(ls[0] - lh[0], ls[1] - lh[1])
  return torso > 0 && Math.abs(ls[1] - rs[1]) / torso < SIDE_RATIO ? 'side' : 'front'
}

export default function GhostOverlay({ subscribe }: OverlayProps) {
  const t = useStrings(strings)
  const [on, setOn] = useState(true)
  const [motion, setMotion] = useState<Motion | null>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const latest = useRef<Kp | null>(null)
  const latestAt = useRef(0)

  useEffect(
    () =>
      subscribe((e) => {
        if (e.type === 'keypoints') {
          latest.current = e
          latestAt.current = performance.now()
        }
        else if (e.type === 'hello')
          loadMotion(e.exercise).then(setMotion, (err) => console.error('[ghost] 動作檔讀不到', err))
      }),
    [subscribe],
  )

  useEffect(() => {
    const canvas = canvasRef.current
    const ctx = canvas?.getContext('2d')
    if (!on || !canvas || !ctx) return
    let raf = 0
    let last = 0
    let draws = 0
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame)
      const kp = latest.current
      if (!kp || now - last < 1000 / MAX_FPS - 2) return
      last = now
      const dpr = window.devicePixelRatio || 1
      const [w, h] = [Math.round(canvas.clientWidth * dpr), Math.round(canvas.clientHeight * dpr)]
      if (canvas.width !== w || canvas.height !== h) Object.assign(canvas, { width: w, height: h })
      ctx.clearRect(0, 0, w, h)
      if (performance.now() - latestAt.current > STALE_MS) return
      drawSkeleton(ctx, userPoints(kp.kp), USER_STYLE)
      if (motion) {
        const ghost = projectPose(poseToJointPositions(motion, now / 1000 / motion.loop_sec), viewOf(kp.kp))
        const aligned = alignToUser(ghost, kp.kp)
        if (aligned.ok) drawSkeleton(ctx, aligned.points, GHOST_STYLE)
        canvas.dataset.aligned = String(aligned.ok)
      }
      // e2e 讀：畫了幾次、畫的是哪一則 keypoints 事件
      canvas.dataset.draws = String(++draws)
      canvas.dataset.seq = String(kp.seq)
    }
    raf = requestAnimationFrame(frame)
    return () => {
      cancelAnimationFrame(raf)
      ctx.clearRect(0, 0, canvas.width, canvas.height)
    }
  }, [on, motion])

  return (
    <div className="pointer-events-none absolute inset-0" data-gc-overlay="ghost">
      <canvas ref={canvasRef} className="size-full" aria-hidden="true" />
      <div className="pointer-events-auto absolute top-(--gc-space-2) right-(--gc-space-2) flex flex-col items-end gap-(--gc-space-1)">
        <button
          type="button"
          aria-pressed={on}
          onClick={() => setOn(!on)}
          className="min-h-(--gc-tap) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-3) text-(length:--gc-text-sm) text-(--gc-fg)"
        >
          {on ? t.toggleOn : t.toggleOff}
        </button>
        {on && (
          <p className="rounded-(--gc-radius) bg-(--gc-surface) px-(--gc-space-2) text-(length:--gc-text-xs) text-(--gc-muted)">
            {t.illustrative}
            {motion && (
              <>
                {' · '}
                <a href={motion.source.url} target="_blank" rel="noreferrer" className="underline">
                  {t.source}
                </a>
              </>
            )}
          </p>
        )}
      </div>
    </div>
  )
}
