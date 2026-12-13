import { useEffect, useRef } from 'react'
import ExercisePreview, { type PreviewMode } from '@/preview/ExercisePreview'
import type { PreviewEngine } from '@/preview/engine'

export type FigureProps = {
  /** 動作代號（對到 `motions/<exerciseId>.json`）；沒有動作檔時卡片裡顯示「還沒有 3D 示範」。 */
  exerciseId: string
  /** 小人畫面的邊長（CSS px，正方形），淺色卡再往外留一圈邊。預設 200。 */
  size?: number
  /** demo＝正確示範（預設）；error＝常見錯誤版。 */
  mode?: PreviewMode
  /** error 模式播哪一條規則的錯誤版。 */
  ruleId?: string
  /**
   * true（預設）：點一下放大、拖曳轉角度（3D 元件原本的行為）。
   * false：小人只播、不能點也不能用鍵盤跳到，點擊交給外面那張卡（選動作的卡片用）。
   */
  interactive?: boolean
  /**
   * true：小人停在目前那一格、不再每幀重畫。
   * 報告頁播影片時用：WebGL 和影片搶同一條合成，沒有 GPU 的機器（CI）會讓影片的播放頭對時落後。
   */
  paused?: boolean
  className?: string
}

/**
 * 會做動作的 3D 小人：3D 示範元件外面包一張淺色卡，在深色頁面上也看得清楚。
 * 一個小人開一個 WebGL 畫面，同一頁最多放 6 個（Spec「3D 小人」）。
 * 卡片不加 transform、overflow-hidden：放大時 3D 元件用 position: fixed 蓋滿畫面，被包住就放不大。
 */
export function Figure({ exerciseId, size = 200, mode = 'demo', ruleId, interactive = true, paused = false, className = '' }: FigureProps) {
  const engine = useRef<PreviewEngine | null>(null)
  const pausedRef = useRef(paused)
  useEffect(() => {
    pausedRef.current = paused
    if (paused) engine.current?.pause()
    else engine.current?.play()
  }, [paused])
  const onReady = (e: PreviewEngine) => {
    engine.current = e
    if (pausedRef.current) e.pause()
  }
  return (
    <div
      data-figure={exerciseId}
      inert={!interactive}
      className={`inline-flex shrink-0 rounded-[calc(var(--gc-radius)+0.375rem)] bg-[#fbfaf7] p-1.5 shadow-[0_4px_14px_rgb(0_0_0/0.35)] ring-1 ring-black/5 ${
        interactive ? '' : 'pointer-events-none'
      } ${className}`}
    >
      <ExercisePreview exerciseId={exerciseId} size={size} mode={mode} ruleId={ruleId} onReady={onReady} />
    </div>
  )
}
