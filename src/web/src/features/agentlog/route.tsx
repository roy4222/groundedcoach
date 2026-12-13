import { lazy } from 'react'
import type { RouteDef } from '@/app/registry'

/** Agent 流程紀錄（ROY-787 prototype）：一組真資料的每一次 MCP 呼叫。不進導覽列。 */
const route = {
  path: '/agent-log',
  Component: lazy(() => import('./AgentLogPage')),
} satisfies RouteDef

export default route
