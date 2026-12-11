import type { ComponentType } from 'react'
import { collectPlugins, hasId } from '../plugins'
import type { LiveFeed, LiveSnapshot } from '../useLiveSession'

/**
 * 提示外掛點：`cues/<名>.ts(x)` 預設匯出 CueDef 就自動載入。提示收事件做反應（文字、之後的語音、交給休息倒數）。
 * 一組超過 MAX_CUES_PER_SET 的提示在狀態機就擋掉了，不會送到這裡。
 * 提示檔只能 `import type` 這個檔（這個檔會 import 所有提示檔）。
 */
export type CueProps = { feed: LiveFeed; snapshot: LiveSnapshot; exercise: string }
export type CueDef = { id: string; Component: ComponentType<CueProps> }

function isCueDef(value: unknown): value is CueDef {
  return hasId(value) && typeof (value as Partial<CueDef>).Component === 'function'
}

export function collectCues(modules: Record<string, unknown>): CueDef[] {
  return collectPlugins('cues', modules, isCueDef)
}

export const cues = collectCues(
  import.meta.glob(['./*.ts', './*.tsx', '!./index.ts', '!./*.test.ts', '!./*.test.tsx', '!./*.strings.ts'], {
    eager: true,
    import: 'default',
  }),
)
