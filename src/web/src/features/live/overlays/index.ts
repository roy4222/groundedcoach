import type { ComponentType } from 'react'
import { collectPlugins, defaultComponent, fileId, type LiveCamera } from '../plugins'
import type { LiveFeed, LiveSnapshot } from '../useLiveSession'

/**
 * 疊圖外掛點：`overlays/<名>.tsx` 預設匯出一個元件就疊在影像上（大字次數、之後的骨架）；id 是檔名。
 * `export const order = 數字`：小的先畫（在下面），預設 50。
 * 疊圖檔只能 `import type` 這個檔（這個檔會 import 所有疊圖檔）。
 */
export type OverlayProps = { feed: LiveFeed; snapshot: LiveSnapshot; exercise: string; camera?: LiveCamera }
export type OverlayDef = { id: string; order: number; Component: ComponentType<OverlayProps> }

export function collectOverlays(modules: Record<string, unknown>): OverlayDef[] {
  return collectPlugins('overlays', modules, (file, mod) => {
    const Component = defaultComponent<OverlayProps>(mod)
    const order = (mod as { order?: unknown }).order ?? 50
    return Component && typeof order === 'number' ? { id: fileId(file), order, Component } : null
  }).sort((a, b) => a.order - b.order || a.id.localeCompare(b.id))
}

export const overlays = collectOverlays(import.meta.glob(['./*.tsx', '!./*.test.tsx'], { eager: true }))
