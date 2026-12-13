import type { ComponentType } from 'react'
import type { Playhead } from '../playhead'
import type { AnalysisData } from '../useAnalysisData'

/** 面板拿到的東西：session、report、series（可能還沒到，是 null）、播放頭、資料警告。 */
export type PanelCtx = AnalysisData & { sessionId: string; playhead: Playhead }

/**
 * 右邊（手機是下面）HUD 面板的外掛點：`panels/<面板>.tsx` 預設匯出 PanelDef 就自動出現，不用改這個檔。
 * order 小的在上面；when 回 false 時這次不顯示（例：沒有序列就不畫曲線）。
 * zone：main（預設）直接排在面板裡；details 收在最下面的「進階」收合區（ROY-782：查核結果、MCP、原始數字、時間與速度、AI 原句）。
 */
export type PanelProps = { ctx: PanelCtx }

export type PanelDef = {
  id: string
  order: number
  zone?: 'main' | 'details'
  when?: (ctx: PanelCtx) => boolean
  Component: ComponentType<PanelProps>
}

export function collectPanels(modules: Record<string, PanelDef>): PanelDef[] {
  const seen = new Set<string>()
  return Object.entries(modules)
    .map(([file, def]) => {
      if (!def || typeof def.id !== 'string' || !def.Component) throw new Error(`${file}：預設匯出要是 {id, order, when?, Component}`)
      if (seen.has(def.id)) throw new Error(`面板 ${def.id} 重複（${file}）`)
      seen.add(def.id)
      return def
    })
    .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id))
}

export const panels = collectPanels(
  import.meta.glob<PanelDef>(['./*.tsx', '!./*.test.tsx'], { eager: true, import: 'default' }),
)
