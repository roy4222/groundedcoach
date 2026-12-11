import type { ComponentType } from 'react'
import type { Report } from '../useAnalysisData'

export type Check = Report['reps'][number]['checks'][number]
export type Sentence = Report['claims'][number]

/**
 * 展開區的外掛點：檢查清單每一列、AI 建議每一句都可以點開，點開後顯示這裡收集到的區塊。
 * 加區塊＝新增 `check-sections/<名>.tsx`，預設匯出 CheckSectionDef，不用改這個檔（內容由 D8b2 加：出處、各選項機率、證據幀、改寫前的原句）。
 * target：'check' 掛在檢查清單的一列底下；'sentence' 掛在建議的一句底下。when 回 false 時這一列／這一句不顯示這塊。
 */
export type CheckSectionProps =
  | { target: 'check'; check: Check; report: Report }
  | { target: 'sentence'; sentence: Sentence; report: Report }

export type CheckSectionDef = {
  id: string
  order: number
  target: 'check' | 'sentence'
  when?: (props: CheckSectionProps) => boolean
  Component: ComponentType<CheckSectionProps>
}

export function collectCheckSections(modules: Record<string, CheckSectionDef>): CheckSectionDef[] {
  const seen = new Set<string>()
  return Object.entries(modules)
    .map(([file, def]) => {
      if (!def || typeof def.id !== 'string' || !def.Component || (def.target !== 'check' && def.target !== 'sentence'))
        throw new Error(`${file}：預設匯出要是 {id, order, target: 'check'|'sentence', when?, Component}`)
      if (seen.has(def.id)) throw new Error(`展開區 ${def.id} 重複（${file}）`)
      seen.add(def.id)
      return def
    })
    .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id))
}

export const checkSections = collectCheckSections(
  import.meta.glob<CheckSectionDef>(['./*.tsx', '!./*.test.tsx'], { eager: true, import: 'default' }),
)

/** 這一列／這一句要顯示的展開區（沒有任何區塊時不顯示展開鈕）。 */
export const sectionsFor = (props: CheckSectionProps, all: readonly CheckSectionDef[] = checkSections) =>
  all.filter((s) => s.target === props.target && (s.when?.(props) ?? true))
