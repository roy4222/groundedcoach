import { type ComponentType, type CSSProperties, useEffect, useRef, useState } from 'react'
import type { PreviewProps } from '@/components/PreviewSlot'
import { defineStrings, useLang, useStrings } from '@/lib/i18n'
// 只 import 型別（編譯後消失）：three 和引擎在掛上畫布時才 import()，首頁的初始包不含 three。
import type { PreviewEngine, PreviewMode } from './engine'
import { pickError } from './errors'
import type { Motion } from './motion-format'

export type { PreviewEngine, PreviewMode }

export interface ExercisePreviewProps {
  /** 動作代號，對到 `motions/<exerciseId>.json`；沒有這個檔就顯示「還沒有 3D 示範」。 */
  exerciseId: string
  /** demo＝正確示範（預設）；error＝常見錯誤版，出錯的部位標紅。 */
  mode?: PreviewMode
  /** error 模式播哪一個錯誤版：動作檔 errors[].id 或 rule_id；不給就第一個。 */
  errorId?: string
  /** error 模式照規則代號挑錯誤版（只比 rule_id）；動作說明頁的 PreviewSlot（D8a3）傳這個。errorId 有給時以 errorId 為準。 */
  ruleId?: string
  /**
   * 縮小時的大小，點一下放大成全畫面，再點縮回。數字＝正方形邊長（CSS px），預設 240。
   * `sm`／`md`／`lg` 是 PreviewSlot 的尺寸代號：它的外框已經定了高度，元件就跟著外框高度走，
   * 正方形、置中；外框比高度還窄時寬度收進外框，不會撐出去。
   */
  size?: number | 'sm' | 'md' | 'lg'
  /** 引擎掛好、第一張要畫了時呼叫（示範頁拿它讀更新率）。 */
  onReady?: (engine: PreviewEngine) => void
  /** PROTOTYPE：透明背景，疊在深色畫面上 */
  transparent?: boolean
}

const strings = defineStrings({
  en: {
    label: '3D demo of the exercise. Drag sideways to turn it; tap to enlarge.',
    labelEnlarged: '3D demo, enlarged. Drag sideways to turn it; tap or press Escape to shrink.',
    loading: 'Loading 3D…',
    missing: 'No 3D demo for this exercise yet',
    failed: "Couldn't start the 3D demo",
    errorBadge: 'Mistake: ',
    shrinkHint: 'Tap to shrink',
  },
  zh: {
    label: '動作的 3D 示範。左右拖曳可以轉視角，點一下放大。',
    labelEnlarged: '放大的 3D 示範。左右拖曳可以轉視角，點一下或按 Esc 縮回。',
    loading: '3D 載入中…',
    missing: '這個動作還沒有 3D 示範',
    failed: '3D 示範開不起來',
    errorBadge: '常見錯誤：',
    shrinkHint: '點一下縮回',
  },
})

/** motions/ 底下的動作檔原文；不是 eager：用到哪個才載哪個。格式檔 motion.schema.json 不是動作，不收。 */
const MOTION_FILES = import.meta.glob<string>(['@motions/*.json', '!@motions/motion.schema.json'], {
  query: '?raw',
  import: 'default',
})

function motionLoader(exerciseId: string): (() => Promise<string>) | null {
  if (!/^[a-z][a-z0-9_]*$/.test(exerciseId)) return null
  const entry = Object.entries(MOTION_FILES).find(([path]) => path.endsWith(`/${exerciseId}.json`))
  return entry ? entry[1] : null
}

/** 頁面底色跟引擎的背景一致（engine.ts 的 BACKGROUND_COLOR），載入前不會閃。 */
const STAGE_BG = 'bg-[#f1f0ec]'

/**
 * 3D 動作示範元件。動作說明頁的 PreviewSlot（D8a3）、錄影畫面都用它；`/preview` 是它的獨立示範頁。
 * 一個元件只開一個 WebGL 畫面：放大是同一個畫布改用 CSS 蓋滿畫面（不用 Fullscreen API，iOS 只部分支援）。
 */
function ExercisePreview({
  exerciseId,
  mode = 'demo',
  errorId,
  ruleId,
  size = 240,
  onReady,
  transparent = false,
}: ExercisePreviewProps) {
  // 尺寸代號（PreviewSlot）：外框的高度由它定（rem），這裡跟著外框走，不另外寫死 px。
  const box: CSSProperties =
    typeof size === 'number' ? { width: size, height: size } : { height: '100%', aspectRatio: '1 / 1', maxWidth: '100%' }
  const center = typeof size === 'number' ? '' : 'mx-auto'
  const t = useStrings(strings)
  const lang = useLang()
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const engineRef = useRef<PreviewEngine | null>(null)
  const onReadyRef = useRef(onReady)
  const modeRef = useRef({ mode, errorId, ruleId })
  const [enlarged, setEnlarged] = useState(false)
  const loader = motionLoader(exerciseId)
  /** 載入結果，記著是哪個動作的：換動作時舊結果自動不算（狀態在渲染時推出來，不在 effect 裡 setState）。 */
  const [loaded, setLoaded] = useState<{ loader: () => Promise<string>; motion: Motion | null } | null>(null)
  const current = loaded && loaded.loader === loader ? loaded : null
  const state = !loader ? 'missing' : !current ? 'loading' : current.motion ? 'ready' : 'failed'
  const activeError = current?.motion && mode === 'error' ? pickError(current.motion, errorId, ruleId) : null

  useEffect(() => {
    onReadyRef.current = onReady
    modeRef.current = { mode, errorId, ruleId }
  })

  // 換動作就整個重建引擎；離開頁面（元件卸下）時 dispose，釋放 WebGL 畫面。
  useEffect(() => {
    if (!loader) return
    let cancelled = false
    let engine: PreviewEngine | null = null
    Promise.all([import('./engine'), import('./motion-format'), loader()])
      .then(([{ PreviewEngine }, { parseMotion }, text]) => {
        const canvas = canvasRef.current
        if (cancelled || !canvas) return
        const motion = parseMotion(text)
        engine = new PreviewEngine({ spinSpeed: 0, transparent })
        engine.setMotion(motion)
        applyMode(engine, modeRef.current.mode, modeRef.current.errorId, modeRef.current.ruleId)
        engine.mount(canvas)
        engineRef.current = engine
        setLoaded({ loader, motion })
        onReadyRef.current?.(engine)
      })
      .catch((error: unknown) => {
        if (cancelled) return
        console.error('[ExercisePreview] 3D 示範開不起來', error)
        setLoaded({ loader, motion: null })
      })
    return () => {
      cancelled = true
      engine?.dispose()
      engineRef.current = null
    }
  }, [loader])

  useEffect(() => {
    const engine = engineRef.current
    if (engine && state === 'ready') applyMode(engine, mode, errorId, ruleId)
  }, [mode, errorId, ruleId, state])

  useEffect(() => {
    if (!enlarged) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setEnlarged(false)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [enlarged])

  if (state === 'missing' || state === 'failed') {
    return (
      <div
        data-testid="exercise-preview"
        data-state={state}
        style={box}
        className={`${center} flex items-center justify-center rounded-(--gc-radius) border border-dashed border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4) text-center text-(length:--gc-text-sm) text-(--gc-muted)`}
      >
        {state === 'missing' ? t.missing : t.failed}
      </div>
    )
  }

  return (
    // 外框固定佔 size×size，放大時裡面的舞台改成 fixed 蓋滿畫面，版面不會跳。
    <div style={box} className={`${center} shrink-0`}>
      <button
        type="button"
        data-testid="exercise-preview"
        data-state={state}
        data-mode={activeError ? 'error' : 'demo'}
        data-rule-id={activeError?.rule_id}
        data-enlarged={enlarged}
        aria-expanded={enlarged}
        aria-label={enlarged ? t.labelEnlarged : t.label}
        onClick={(e) => {
          // 拖曳放開時瀏覽器也會送 click，那次不算「點一下」；鍵盤（Enter、空白鍵）的 click 沒有 detail，不受影響。
          if (e.detail > 0 && engineRef.current?.wasDrag()) return
          setEnlarged((v) => !v)
        }}
        className={`${transparent ? 'bg-transparent' : STAGE_BG} block cursor-grab overflow-hidden p-0 ${
          enlarged ? 'fixed inset-0 z-50 h-dvh w-screen' : 'relative h-full w-full rounded-(--gc-radius)'
        }`}
      >
        <canvas ref={canvasRef} className="block h-full w-full" style={{ touchAction: 'pan-y' }} />
        {state === 'loading' && (
          <span className="absolute inset-0 flex items-center justify-center text-(length:--gc-text-sm) text-(--gc-muted)">
            {t.loading}
          </span>
        )}
        {activeError && (
          <span className="absolute top-(--gc-space-2) left-(--gc-space-2) rounded-full bg-[#d92a1f] px-(--gc-space-2) py-(--gc-space-1) text-(length:--gc-text-xs) font-semibold text-white">
            {t.errorBadge}
            {activeError.name[lang]}
          </span>
        )}
        {enlarged && (
          <span className="absolute right-(--gc-space-4) bottom-(--gc-space-4) rounded-full bg-black/60 px-(--gc-space-3) py-(--gc-space-1) text-(length:--gc-text-sm) text-white">
            {t.shrinkHint}
          </span>
        )}
      </button>
    </div>
  )
}

// 動作說明頁的 PreviewSlot 用 import.meta.glob 找這個元件，那邊的型別只是斷言：
// 這裡用 satisfies 對它的 PreviewProps，props 對不上時 tsc 就紅（不然要到 e2e 疊起來才發現）。
export default ExercisePreview satisfies ComponentType<PreviewProps>

/** 套模式；error 模式但動作檔沒有這個錯誤版時播示範並警告（說明頁不該因此整頁壞掉）。 */
function applyMode(engine: PreviewEngine, mode: PreviewMode, errorId: string | undefined, ruleId: string | undefined): void {
  const motion = engine.currentMotion
  const error = motion ? pickError(motion, errorId, ruleId) : null
  if (mode === 'error' && motion && !error) {
    console.warn(`[ExercisePreview] ${motion.id} 沒有錯誤版 ${errorId ?? ruleId ?? ''}，改播示範`)
    engine.setMode('demo')
    return
  }
  // 交給引擎的是已經挑好的 errors[].id（不重複），引擎不用再猜是 id 還是 rule_id。
  engine.setMode(mode, error?.id ?? errorId)
}
