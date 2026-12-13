import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { McpUsage } from '@contracts/mcp_usage'
import { findMissing } from '@/lib/i18n'
import { panels } from './index'
import mcp, { totalCalls } from './mcp'
import strings from './mcp.strings'

const fixture = JSON.parse(readFileSync(new URL('../../../../../../contracts/fixtures/mcp_usage/done.json', import.meta.url), 'utf8'))
const SEVEN = ['vision', 'standards', 'judge', 'verifier', 'profile', 'session', 'coach']

describe('細節的 MCP 小表（ROY-762）', () => {
  it('收在進階、緊接在查核結果（看不到的項目）後面；沒有報告（沒有 job_id）不顯示', () => {
    const details = panels.filter((p) => p.zone === 'details').map((p) => p.id)
    expect(details.indexOf('mcp')).toBe(details.indexOf('not_visible') + 1)
    expect(mcp.when({ report: null } as never)).toBe(false)
    expect(mcp.when({ report: { trace: { job_id: 'job-demo-0001' } } } as never)).toBe(true)
  })
  it('mock 的範例照合約、7 個 namespace 全列（沒用到的是 0），總次數是各列加總', () => {
    const usage = McpUsage.parse(fixture)
    expect(usage.namespaces.map((n) => n.namespace)).toEqual(SEVEN)
    expect(usage.namespaces.find((n) => n.namespace === 'verifier')?.calls).toBe(0)
    expect(totalCalls(usage)).toBe(21)
  })
  it('完整流程紀錄的連結在主畫面、緊接在最上面那塊後面（不收在進階，ROY-792）；沒有 job_id 不顯示', () => {
    const link = panels.find((p) => p.id === 'agent_log')!
    expect(link.zone ?? 'main').toBe('main')
    const main = panels.filter((p) => (p.zone ?? 'main') === 'main').map((p) => p.id)
    expect(main.indexOf('agent_log')).toBe(main.indexOf('header') + 1)
    expect(link.when?.({ report: null } as never)).toBe(false)
    expect(link.when?.({ report: { trace: { job_id: 'job-demo-0001' } } } as never)).toBe(true)
  })
  it('中英字串齊全', () => {
    expect(findMissing(strings)).toEqual([])
    expect(strings.zh.mcpCalls).toBe('呼叫次數')
    expect(strings.zh.mcpFailed).toBe('失敗')
  })
})
