/**
 * API client 丟的兩種錯：
 * - ApiError：後端回錯誤（`{error:{code,message}}`）、連不上（code＝unreachable）、沒有這個模式的來源。
 * - ContractError：後端回了成功，但格式不合合約。帶 schema 名與欄位路徑，壞資料不交給畫面。
 */
export class ApiError extends Error {
  override name = 'ApiError'
  readonly code: string
  /** HTTP 狀態碼；連不上時是 null */
  readonly status: number | null

  constructor(code: string, message: string, status: number | null = null, options?: ErrorOptions) {
    super(message, options)
    this.code = code
    this.status = status
  }
}

export class ContractError extends Error {
  override name = 'ContractError'
  /** 合約裡的 schema 名（例：JobStatus） */
  readonly schema: string
  /** 每個不合的地方：`$.stages[2].state: Invalid option…` */
  readonly issues: string[]

  constructor(schema: string, issues: string[]) {
    super(`回應不合合約 ${schema}：${issues.join('；')}`)
    this.schema = schema
    this.issues = issues
  }
}

/** zod 的 issue path 轉成 `$.stages[2].state`（跟 contracts 的 check 同一種寫法）。 */
export function issuePath(path: readonly PropertyKey[]): string {
  return path.reduce<string>((s, k) => (typeof k === 'number' ? `${s}[${k}]` : `${s}.${String(k)}`), '$')
}
