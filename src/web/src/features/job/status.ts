import { ApiError, ContractError } from '@/lib/api/errors'

/** 輪詢工作狀態時的錯，畫面分四種顯示。 */
export type JobError =
  | { kind: 'unreachable'; detail: string }
  | { kind: 'not_found'; detail: string }
  | { kind: 'contract'; detail: string }
  | { kind: 'other'; detail: string }

/**
 * 連不上：client 的 `unreachable`（網路斷、10 秒沒回應），或代理層的 502／503／504
 * （Pi 離線時 Cloudflare 回的是 HTML，不是我們的錯誤格式）。
 */
const GATEWAY = new Set(['unreachable', 'http_502', 'http_503', 'http_504', 'http_520', 'http_521', 'http_522', 'http_523', 'http_524'])

export function describeJobError(error: Error): JobError {
  if (error instanceof ContractError) return { kind: 'contract', detail: error.message }
  if (error instanceof ApiError) {
    if (GATEWAY.has(error.code)) return { kind: 'unreachable', detail: error.message }
    if (error.code === 'not_found') return { kind: 'not_found', detail: error.message }
    return { kind: 'other', detail: `${error.code}: ${error.message}` }
  }
  return { kind: 'other', detail: error.message }
}

/** 代入字串裡的 `{名字}`。 */
export function fill(template: string, vars: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (m, key: string) => (key in vars ? String(vars[key]) : m))
}
