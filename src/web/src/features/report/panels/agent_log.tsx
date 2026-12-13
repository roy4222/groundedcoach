import { Link } from 'react-router'
import { PATHS, toPath } from '@/app/paths'
import { useStrings } from '@/lib/i18n'
import type { PanelDef, PanelProps } from './index'
import strings from './mcp.strings'

/**
 * 連到這個工作的 Agent 流程紀錄（ROY-787 的頁，/agent-log/:jobId）。ROY-792：原本在「進階」裡 MCP 小表下面，
 * 不展開就點不到；改放在主畫面最上面（分數與總結下面）一行小字，版面不動。沒有報告（沒有 job_id）時不顯示。
 */
function AgentLogLink({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const jobId = ctx.report?.trace.job_id
  if (!jobId) return null
  return (
    <p className="mt-2 text-right">
      <Link
        to={toPath(PATHS.agentLog, { jobId })}
        data-testid="agent-log-link"
        className="text-[13px] text-(--gc-accent) underline-offset-2 hover:underline"
      >
        {t.mcpLog} →
      </Link>
    </p>
  )
}

/** 緊接在最上面（header，order 10）後面。 */
export default {
  id: 'agent_log',
  order: 15,
  when: (ctx) => Boolean(ctx.report?.trace.job_id),
  Component: AgentLogLink,
} satisfies PanelDef
