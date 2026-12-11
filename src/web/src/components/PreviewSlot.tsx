import { Box } from 'lucide-react'
import { Component, lazy, Suspense, type ComponentType, type ReactNode } from 'react'
import { useStrings } from '@/lib/i18n'
import strings from './PreviewSlot.strings'

export type PreviewProps = {
  exerciseId: string
  /** demo：標準動作；error：常見錯誤版（ruleId 對到目錄 common_errors 的 rule_id） */
  mode: 'demo' | 'error'
  size: 'sm' | 'md' | 'lg'
  ruleId?: string
}

/**
 * 3D 預覽位。D9a3 新增 `src/preview/ExercisePreview.tsx`（預設匯出元件，props 同 PreviewProps）就自動接上；
 * 沒有這個檔時顯示占位框、不報錯。不直接 import 那個檔（還不存在），用 import.meta.glob 找。
 */
const found = Object.values(import.meta.glob<{ default: ComponentType<PreviewProps> }>('@/preview/ExercisePreview.tsx'))
const Preview = found[0] ? lazy(found[0]) : null

const HEIGHT = { sm: 'h-40', md: 'h-64', lg: 'h-80' } as const
const frame =
  'flex h-full flex-col items-center justify-center gap-(--gc-space-2) rounded-(--gc-radius) border-2 border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4) text-center'

/** 預覽元件載入或畫的時候出錯：退回占位框，不讓整頁壞掉。 */
class Fallback extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  override state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  override render() {
    return this.state.failed ? this.props.fallback : this.props.children
  }
}

export function PreviewSlot(props: PreviewProps) {
  const t = useStrings(strings)
  const placeholder = (
    <div data-testid="preview-placeholder" className={`${frame} border-dashed text-(--gc-muted)`}>
      <Box aria-hidden className="size-8" />
      <span className="text-(length:--gc-text-sm)">{props.mode === 'error' ? t.soon_error : t.soon_demo}</span>
    </div>
  )
  // 元件還在下載：跟「即將加入」分開，不要讓使用者以為沒有示範
  const loading = (
    <div data-testid="preview-loading" className={`${frame} text-(--gc-muted)`}>
      <span className="text-(length:--gc-text-sm)">{t.loading}</span>
    </div>
  )
  return (
    <figure aria-label={t.label} data-testid="preview-slot" data-mode={props.mode} className={`w-full ${HEIGHT[props.size]}`}>
      {Preview ? (
        <Fallback key={`${props.exerciseId}|${props.mode}|${props.ruleId ?? ''}`} fallback={placeholder}>
          <Suspense fallback={loading}>
            <Preview {...props} />
          </Suspense>
        </Fallback>
      ) : (
        placeholder
      )}
    </figure>
  )
}
