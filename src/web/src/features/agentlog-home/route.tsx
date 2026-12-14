import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/**
 * AI 流程紀錄的入口頁（ROY-796）：左邊導覽列「AI 流程紀錄」不在即時頁時進這裡。
 * 導覽列是外殼固定的那一排（App.tsx），這裡不填 nav。一個工作的紀錄頁在 features/agentlog（/agent-log/:jobId）。
 */
const route = {
  path: PATHS.agentLogHome,
  Component: lazy(() => import('./AgentLogHomePage')),
} satisfies RouteDef

export default route
