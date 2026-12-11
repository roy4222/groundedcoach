import type { ComponentType } from 'react'
import { collectPlugins, defaultComponent, fileId, type LiveCamera } from '../plugins'
import type { LiveFeed, LiveSnapshot } from '../useLiveSession'

/**
 * 提示外掛點：`cues/<名>.ts(x)` 預設匯出一個元件就自動載入（id 是檔名）。提示收事件做反應：
 * 文字、之後的語音、交給休息倒數。不顯示東西的提示回 null 就好。
 * 一組超過 MAX_CUES_PER_SET 的提示在狀態機就擋掉了，不會送到這裡。
 * 提示檔只能 `import type` 這個檔（這個檔會 import 所有提示檔）。
 */
export type CueProps = { feed: LiveFeed; snapshot: LiveSnapshot; exercise: string; camera?: LiveCamera }
export type CueDef = { id: string; Component: ComponentType<CueProps> }

export function collectCues(modules: Record<string, unknown>): CueDef[] {
  return collectPlugins('cues', modules, (file, mod) => {
    const Component = defaultComponent<CueProps>(mod)
    return Component ? { id: fileId(file), Component } : null
  })
}

export const cues = collectCues(
  import.meta.glob(['./*.ts', './*.tsx', '!./index.ts', '!./*.test.ts', '!./*.test.tsx', '!./*.strings.ts'], {
    eager: true,
  }),
)
