import type { z } from 'zod'
import type { Endpoint } from '@contracts/common'
import { ContractError, issuePath } from './errors'

/**
 * 端點表直接讀合約（`contracts/src/<概念>.ts` 的 endpoints＋schemas），自動收新概念，這裡不寫死任何端點。
 * 只實作合約，不改合約。
 */
type ContractModule = { schemas?: Record<string, z.ZodType>; endpoints?: Endpoint[] }
export type ResolvedEndpoint = Endpoint & { schemaName: string; schema: z.ZodType }

export function collectEndpoints(modules: Record<string, ContractModule>): Map<string, ResolvedEndpoint> {
  const table = new Map<string, ResolvedEndpoint>()
  for (const [file, mod] of Object.entries(modules)) {
    if (!mod.endpoints || !mod.schemas) continue // common.ts 之類的共用檔
    for (const ep of mod.endpoints) {
      if (ep.response === null) continue // 回二進位（關鍵幀、影片），不經 client
      const schema = mod.schemas[ep.response]
      if (!schema) throw new Error(`${file}：${ep.method} ${ep.path} 的回應 ${ep.response} 不在 schemas 裡`)
      const key = `${ep.method} ${ep.path}`
      if (table.has(key)) throw new Error(`${file}：${key} 在別的合約檔已經定義過`)
      table.set(key, { ...ep, schemaName: ep.response, schema })
    }
  }
  return table
}

const endpoints = collectEndpoints(import.meta.glob<ContractModule>('@contracts/*.ts', { eager: true }))

/** 用合約的路徑樣板找端點，例：`findEndpoint('GET', '/api/jobs/{job_id}')`。 */
export function findEndpoint(method: Endpoint['method'], path: string): ResolvedEndpoint {
  const ep = endpoints.get(`${method} ${path}`)
  if (!ep) throw new Error(`合約沒有這個端點：${method} ${path}`)
  return ep
}

/** 成功的回應要狀態碼對、格式合合約；不合就丟 ContractError。回傳的是 zod 驗過（parse 後）的資料。 */
export function checkResponse<T>(ep: ResolvedEndpoint, status: number, data: unknown): T {
  if (status !== ep.status) throw new ContractError(ep.schemaName, [`HTTP 狀態碼要是 ${ep.status}，收到 ${status}`])
  const parsed = ep.schema.safeParse(data)
  if (!parsed.success)
    throw new ContractError(
      ep.schemaName,
      parsed.error.issues.map((i) => `${issuePath(i.path)}: ${i.message}`),
    )
  return parsed.data as T
}
