import type { ComponentType } from 'react'
import { collectPlugins, hasId } from '../plugins'
import type { LiveFeed, LiveSnapshot } from '../useLiveSession'

/**
 * 疊圖外掛點：`overlays/<名>.tsx` 預設匯出 OverlayDef 就疊在影像上（大字次數、之後的骨架）。
 * order 小的先畫（在下面）。疊圖檔只能 `import type` 這個檔（這個檔會 import 所有疊圖檔）。
 */
export type OverlayProps = { feed: LiveFeed; snapshot: LiveSnapshot; exercise: string }
export type OverlayDef = { id: string; order: number; Component: ComponentType<OverlayProps> }

function isOverlayDef(value: unknown): value is OverlayDef {
  const def = value as Partial<OverlayDef>
  return hasId(value) && typeof def.Component === 'function' && typeof def.order === 'number'
}

export function collectOverlays(modules: Record<string, unknown>): OverlayDef[] {
  return collectPlugins('overlays', modules, isOverlayDef).sort((a, b) => a.order - b.order)
}

export const overlays = collectOverlays(
  import.meta.glob(['./*.tsx', '!./*.test.tsx'], { eager: true, import: 'default' }),
)
