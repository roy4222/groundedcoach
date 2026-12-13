import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/** Agent 流程紀錄（ROY-787）：一個工作的每一次 MCP 呼叫。從報告頁最上面的連結（ROY-792，report/panels/agent_log.tsx）連過來，不放導覽列。 */
const route = {
  path: PATHS.agentLog,
  Component: lazy(() => import('./AgentLogPage')),
} satisfies RouteDef

export default route
