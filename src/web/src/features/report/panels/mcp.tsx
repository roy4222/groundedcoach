import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import type { z } from 'zod'
import type { McpUsage as McpUsageSchema } from '@contracts/mcp_usage'
import { PATHS, toPath } from '@/app/paths'
import { SectionTitle } from '@/components/hud/blocks'
import { api } from '@/lib/api/client'
import { useStrings } from '@/lib/i18n'
import type { PanelDef, PanelProps } from './index'
import strings from './mcp.strings'
import { fill } from './top.strings'

export type McpUsage = z.infer<typeof McpUsageSchema>

type Load = { status: 'loading' } | { status: 'ready'; usage: McpUsage } | { status: 'error' }

/** 全部呼叫次數（表頭右邊的「共 N 次」）。 */
export const totalCalls = (usage: McpUsage) => usage.namespaces.reduce((n, ns) => n + ns.calls, 0)

/**
 * 這次分析用到的 MCP（Spec：海報寫 7 個 MCP server，報告頁要看得到）：`GET /api/jobs/{job_id}/mcp`，
 * 每個 namespace 一列（沒用到的也列，次數 0）：namespace、呼叫次數、失敗次數。順序照後端（分析流程），前端不重排。
 */
function Mcp({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const jobId = ctx.report?.trace.job_id ?? null
  const [load, setLoad] = useState<Load>({ status: 'loading' })
  useEffect(() => {
    if (!jobId) return
    const ctl = new AbortController() // 換 session 時整頁重掛（useAnalysisData），job_id 在這裡不會變
    api
      .get<McpUsage>('/api/jobs/{job_id}/mcp', { params: { job_id: jobId }, signal: ctl.signal })
      .then((usage) => setLoad({ status: 'ready', usage }))
      .catch(() => {
        if (!ctl.signal.aborted) setLoad({ status: 'error' })
      })
    return () => ctl.abort()
  }, [jobId])
  const usage = load.status === 'ready' ? load.usage : null
  return (
    <section data-testid="mcp" data-state={load.status}>
      <SectionTitle right={usage && fill(t.mcpTotal, { calls: String(totalCalls(usage)) })}>{t.mcpTitle}</SectionTitle>
      {load.status === 'loading' && <p className="text-[13px] opacity-60">{t.mcpLoading}</p>}
      {load.status === 'error' && <p className="text-[13px] opacity-60">{t.mcpUnavailable}</p>}
      {usage && (
        <table className="w-full text-[13px]">
          <thead>
            <tr className="opacity-60">
              <th scope="col" className="text-left font-normal">{t.mcpNamespace}</th>
              <th scope="col" className="text-right font-normal">{t.mcpCalls}</th>
              <th scope="col" className="text-right font-normal">{t.mcpFailed}</th>
            </tr>
          </thead>
          <tbody>
            {usage.namespaces.map((ns) => (
              <tr key={ns.namespace} data-mcp-ns={ns.namespace} className={ns.calls === 0 ? 'opacity-50' : undefined}>
                <td className="font-mono">{ns.namespace}</td>
                <td className="text-right tabular-nums" data-mcp-calls>{ns.calls}</td>
                <td className="text-right tabular-nums" data-mcp-failed>{ns.failed}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {/* ROY-787：每一次呼叫照時間列出的完整流程紀錄 */}
      {jobId && (
        <Link to={toPath(PATHS.agentLog, { jobId })} data-testid="agent-log-link" className="mt-2 inline-block text-[13px] text-(--gc-accent) underline-offset-2 hover:underline">
          {t.mcpLog} →
        </Link>
      )}
    </section>
  )
}

/** 進階裡，緊接在查核結果（檢查清單、看不到的項目）後面；沒有報告（沒有 job_id）時不顯示。 */
export default {
  id: 'mcp',
  order: 140,
  zone: 'details',
  when: (ctx) => Boolean(ctx.report?.trace.job_id),
  Component: Mcp,
} satisfies PanelDef
