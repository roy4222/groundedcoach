/**
 * 即時頁開著時，AI 流程紀錄的連結用新分頁開（ROY-796 審查 P2-3）：同分頁切過去即時頁會卸載，這組做到一半的就丟了。
 * 導覽列（App.tsx 的 useAgentLogLink）和即時頁細節裡的連結（LivePanel）都用這一個，不在即時頁時同分頁。
 */
import { useSyncExternalStore } from 'react'
import { isLivePageOpen, subscribeLiveLog } from './liveLog'

export const NEW_TAB = { target: '_blank', rel: 'noopener' } as const

/** 即時頁開著：`{ target: '_blank', rel: 'noopener' }`（展開到 <a>／<Link> 上）；不然是空物件。伺服器渲染（測試）照目前的值。 */
export function useLiveNewTab(): typeof NEW_TAB | Record<string, never> {
  return useSyncExternalStore(subscribeLiveLog, isLivePageOpen, isLivePageOpen) ? NEW_TAB : {}
}
