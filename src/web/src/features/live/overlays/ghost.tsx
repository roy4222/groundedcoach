import { PersonStanding } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { KEYPOINT_NAMES } from '@contracts/common'
import { useStrings } from '@/lib/i18n'
import { alignToUser, cameraFor, DEFAULT_MIN_SCORE, userKeypoints, type Rect, type UserKeypoints } from '@/lib/overlay/align'
import { drawSkeleton, type SkeletonStyle } from '@/lib/overlay/draw'
import { projectPose, type KnownView, type Pose2d } from '@/lib/overlay/project'
import { parseMotion, type Motion } from '@/preview/motion-format'
import { poseToJointPositions } from '@/preview/pose'
import type { FeedEvent } from '../protocol'
import type { OverlayProps } from './index'
import strings from './ghost.strings'

/**
 * 即時畫面的標準姿勢疊圖（D8d1 的 overlays 外掛點）：本人骨架＋半透明的標準骨架。
 * 計算用 D8e2（lib/overlay）：userKeypoints → cameraFor → projectPose → alignToUser → drawSkeleton，跟分析畫面同一套。
 * 本人的點來自 `keypoints` 事件；標準骨架照動作檔的節奏循環，每算到一下就從頭（進度 0＝底部）。
 * 沒收到 keypoints、超過 STALE_MS 沒更新、或對不齊（髖、肩沒入鏡）的時候不畫。疊圖只是示意，不當判斷依據。
 */

/** 畫在大字次數（hud，10）底下。 */
export const order = 5

type Points = Extract<FeedEvent, { type: 'keypoints' }>['points']

/** 手機上每秒最多畫幾次：省 CPU 給相機和傳輸。 */
const MAX_FPS = 30
/** keypoints 超過這麼久沒更新（人走出畫面、斷線）就不畫，免得畫面上留著舊姿勢。 */
export const STALE_MS = 1000
/** 肩寬比軀幹長小於這個，當成側面拍（即時沒有後端的視角）。 */
const SIDE_RATIO = 0.35
/** 本人：青綠；標準：半透明橘色，畫在本人底下（顏色跟分析畫面一樣）。 */
const USER_STYLE: SkeletonStyle = { color: '#2dd4bf', width: 3, outline: 'rgba(0,0,0,0.45)', joint: 3 }
const GHOST_STYLE: SkeletonStyle = { color: '#fb923c', width: 6, alpha: 0.6, outline: 'rgba(0,0,0,0.45)', joint: 3.5 }

/** motions/<id>.json 的原文（每個小於 5 KB），照 exercise 挑。 */
const MOTION_FILES = import.meta.glob<string>('@motions/*.json', { eager: true, query: '?raw', import: 'default' })
const motions = new Map<string, Motion | null>()

function motionFor(exercise: string): Motion | null {
  if (!motions.has(exercise)) {
    const raw = Object.entries(MOTION_FILES).find(([path]) => path.endsWith(`/${exercise}.json`))?.[1]
    let motion: Motion | null = null
    try {
      motion = raw ? parseMotion(raw) : null
    } catch (err) {
      console.error(`[ghost] 動作檔 ${exercise} 格式不對`, err)
    }
    motions.set(exercise, motion)
  }
  return motions.get(exercise) ?? null
}

/** 影片用 object-cover 顯示時，整張影像在畫布上的範圍（CSS px；超出畫布的部分被裁掉）。 */
export function coverRect(boxW: number, boxH: number, videoW: number, videoH: number): Rect {
  if (!(videoW > 0 && videoH > 0)) return { x: 0, y: 0, w: boxW, h: boxH }
  const s = Math.max(boxW / videoW, boxH / videoH)
  const w = videoW * s
  const h = videoH * s
  return { x: (boxW - w) / 2, y: (boxH - h) / 2, w, h }
}

const usable = (user: UserKeypoints, name: string) => {
  const p = user[name]
  return p && p.inFrame && p.score >= DEFAULT_MIN_SCORE ? p : undefined
}

/** 即時沒有後端給的視角：兩肩都看得到、肩寬夠寬才當正面，否則當側面。 */
export function viewOf(user: UserKeypoints): KnownView {
  const [ls, rs] = [usable(user, 'left_shoulder'), usable(user, 'right_shoulder')]
  const hip = usable(user, 'left_hip') ?? usable(user, 'right_hip')
  if (!ls || !rs || !hip) return 'side'
  const torso = Math.hypot((ls.x + rs.x) / 2 - hip.x, (ls.y + rs.y) / 2 - hip.y)
  return torso > 0 && Math.hypot(ls.x - rs.x, ls.y - rs.y) / torso < SIDE_RATIO ? 'side' : 'front'
}

export default function GhostOverlay({ feed, snapshot, exercise, camera }: OverlayProps) {
  const t = useStrings(strings)
  const [on, setOn] = useState(true)
  const motion = motionFor(exercise)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  /** 最新一則 keypoints、收到的時間、這一組第幾則 */
  const latest = useRef<{ points: Points; at: number; n: number } | null>(null)
  const repAt = useRef(0)
  const cameraRef = useRef(camera)

  useEffect(() => {
    cameraRef.current = camera
  }, [camera])

  // 換一組就清掉上一組的點
  useEffect(() => {
    latest.current = null
  }, [snapshot.setNo])

  useEffect(
    () =>
      feed.subscribe((e) => {
        if (e.type === 'keypoints')
          latest.current = { points: e.points, at: performance.now(), n: (latest.current?.n ?? 0) + 1 }
        else if (e.type === 'rep_counted') repAt.current = performance.now()
      }),
    [feed],
  )

  useEffect(() => {
    const canvas = canvasRef.current
    const ctx = canvas?.getContext('2d')
    if (!on || !canvas || !ctx) return
    let raf = 0
    let last = 0
    let draws = 0
    let dirty = false
    const clear = () => {
      ctx.setTransform(1, 0, 0, 1, 0, 0)
      ctx.clearRect(0, 0, canvas.width, canvas.height)
    }
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame)
      if (now - last < 1000 / MAX_FPS - 2) return
      last = now
      const kp = latest.current
      if (!kp || performance.now() - kp.at > STALE_MS) {
        if (dirty) clear()
        dirty = false
        return
      }
      const dpr = window.devicePixelRatio || 1
      const [cssW, cssH] = [canvas.clientWidth, canvas.clientHeight]
      const [w, h] = [Math.round(cssW * dpr), Math.round(cssH * dpr)]
      if (canvas.width !== w || canvas.height !== h) Object.assign(canvas, { width: w, height: h })
      clear()
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      dirty = true

      const video = cameraRef.current?.video()
      const rect = coverRect(cssW, cssH, video?.videoWidth ?? 0, video?.videoHeight ?? 0)
      const user = userKeypoints(kp.points, KEYPOINT_NAMES, rect)
      if (motion) {
        const view = viewOf(user)
        const phase = (((now - repAt.current) / 1000 / motion.loop_sec) % 1 + 1) % 1
        const ghost = projectPose(poseToJointPositions(motion, phase), cameraFor(view, user))
        const aligned = alignToUser(ghost, user, { allowOneSide: view === 'side' })
        if (aligned.ok) drawSkeleton(ctx, aligned.points, GHOST_STYLE)
        canvas.dataset.aligned = String(aligned.ok)
      }
      const drawn = drawSkeleton(ctx, visible(user), USER_STYLE)
      // e2e 讀：畫了幾次、畫的是這一組第幾則 keypoints、本人右手腕畫在哪
      canvas.dataset.draws = String(++draws)
      canvas.dataset.kp = String(kp.n)
      const wrist = drawn.right_wrist
      canvas.dataset.wrist = wrist ? `${Math.round(wrist.x)},${Math.round(wrist.y)}` : ''
    }
    raf = requestAnimationFrame(frame)
    return () => {
      cancelAnimationFrame(raf)
      clear()
    }
  }, [on, motion])

  return (
    <div className="pointer-events-none absolute inset-0" data-gc-overlay="ghost">
      <canvas ref={canvasRef} className="size-full" aria-hidden="true" />
      {/*
        右邊中間一欄（由上往下）：疊圖開關、語音開關（cues/voice.tsx）、「示意」、語音的停用說明。
        避開左上的大字次數、右上的 3D 預覽位、下面的文字提示。位置都用固定的高度算，兩個外掛才不會疊在一起。
      */}
      <button
        type="button"
        aria-pressed={on}
        aria-label={t.label}
        title={on ? t.toggleOn : t.toggleOff}
        onClick={() => setOn(!on)}
        className={`pointer-events-auto absolute right-(--gc-space-2) top-[calc(50%_-_var(--gc-tap)_-_var(--gc-space-1)/2)] grid size-(--gc-tap) place-items-center rounded-full border border-(--gc-border) ${on ? 'bg-(--gc-accent) text-(--gc-accent-fg)' : 'bg-(--gc-surface) text-(--gc-fg)'}`}
      >
        <PersonStanding aria-hidden className="size-5" />
      </button>
      {/* 「示意」固定一行、高 1.5rem（h-6），排在語音開關底下；語音的停用說明再排在它下面 */}
      {on && (
        <p
          data-testid="ghost-note"
          title={t.illustrativeLong}
          className="absolute right-(--gc-space-2) top-[calc(50%_+_var(--gc-tap)_+_var(--gc-space-1)*1.5)] flex h-6 items-center gap-1 whitespace-nowrap rounded-(--gc-radius) bg-(--gc-surface) px-(--gc-space-2) text-(length:--gc-text-xs) text-(--gc-muted)"
        >
          <span aria-hidden className="inline-block size-2 rounded-full bg-[#fb923c]" />
          <span aria-hidden>{t.illustrative}</span>
          <span className="sr-only">{t.illustrativeLong}</span>
          {motion && (
            <a href={motion.source.url} target="_blank" rel="noreferrer" className="pointer-events-auto underline">
              {t.source}
            </a>
          )}
        </p>
      )}
    </div>
  )
}

/** 只畫看得到的點（畫面內、信心夠）。 */
function visible(user: UserKeypoints): Pose2d {
  const out: Pose2d = {}
  for (const name of Object.keys(user)) if (usable(user, name)) out[name] = user[name]!
  return out
}
