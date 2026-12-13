import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type Ref, type SyntheticEvent } from 'react'
import { drawStage, type Bone, type Fit, type Keypoint, type Marker, type Size, type SkeletonKind } from './skeleton'

/**
 * 影片疊骨架的舞台：video＋canvas 疊在一起，骨架只畫在影片實際看得到的範圍（contain 的黑邊、cover 裁掉的地方都不畫）。
 * - points：這一幀的點（null＝沒偵測到人），照原始畫面給；skeleton 選連線（MediaPipe 33 點或 COCO 17 點）。
 * - mirror 只影響顯示：影片和骨架一起左右翻，points 不改。highlight 是加粗的線，markers 是 ①②③。
 * - 影片尺寸從 video 讀；沒有影片（例：只有骨架序列）時用 mediaSize。videoRef／src 交給呼叫端（鏡頭用 srcObject）。
 * - 顏色讀外層的 --gc-bone、--gc-bone-hi、--gc-mark-1～3、--gc-stage、--gc-font-num。
 */
export function Stage(props: {
  points: readonly (Keypoint | null)[] | null
  skeleton?: SkeletonKind
  highlight?: readonly Bone[]
  markers?: readonly Marker[]
  mirror?: boolean
  fit?: Fit
  mediaSize?: Size
  src?: string
  videoRef?: Ref<HTMLVideoElement>
  className?: string
  style?: CSSProperties
  children?: ReactNode
}) {
  const { points, skeleton = 'mediapipe33', highlight, markers, mirror = false, fit = 'contain', mediaSize } = props
  const boxRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [box, setBox] = useState<Size>({ w: 0, h: 0 })
  const [videoSize, setVideoSize] = useState<Size | null>(null)
  const media = videoSize ?? mediaSize

  useLayoutEffect(() => {
    const el = boxRef.current
    if (!el) return
    const measure = () => setBox({ w: el.clientWidth, h: el.clientHeight })
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useLayoutEffect(() => {
    const canvas = canvasRef.current
    const ctx = canvas?.getContext('2d')
    if (!canvas || !ctx || !boxRef.current) return
    const dpr = window.devicePixelRatio || 1
    if (canvas.width !== Math.round(box.w * dpr)) canvas.width = Math.round(box.w * dpr)
    if (canvas.height !== Math.round(box.h * dpr)) canvas.height = Math.round(box.h * dpr)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, box.w, box.h)
    if (!points || !media?.w || !media.h || !box.w || !box.h) return
    const css = getComputedStyle(boxRef.current)
    const v = (name: string) => css.getPropertyValue(name).trim()
    const colors = { bone: v('--gc-bone'), boneHi: v('--gc-bone-hi'), dot: v('--gc-stage'), font: v('--gc-font-num'), marks: [v('--gc-mark-1'), v('--gc-mark-2'), v('--gc-mark-3')] as const }
    drawStage(ctx, { box, media: { w: media.w, h: media.h }, fit, mirror, points, skeleton, colors, highlight, markers })
  }, [points, box, media?.w, media?.h, mirror, fit, skeleton, highlight, markers])

  const onSize = (e: SyntheticEvent<HTMLVideoElement>) => {
    const { videoWidth: w, videoHeight: h } = e.currentTarget
    setVideoSize(w && h ? { w, h } : null)
  }
  const cls = `${fit === 'contain' ? 'object-contain' : 'object-cover'}${mirror ? ' -scale-x-100' : ''}`
  return (
    <div ref={boxRef} style={props.style} className={`relative overflow-hidden bg-(--gc-stage) ${props.className ?? ''}`}>
      <video ref={props.videoRef} src={props.src} playsInline muted onLoadedMetadata={onSize} onResize={onSize} className={`absolute inset-0 size-full ${cls}`} />
      <canvas ref={canvasRef} aria-hidden className="pointer-events-none absolute inset-0 size-full" />
      {props.children}
    </div>
  )
}
