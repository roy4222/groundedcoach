import type { z } from 'zod'
import { ErrorResponse } from '@contracts/common'
import type { JobCreated, UPLOAD_FIELDS } from '@contracts/job'
import type { Lang } from '@/lib/i18n'
import { checkResponse, findEndpoint, type ResolvedEndpoint } from './contract'
import { ApiError, ContractError } from './errors'
import { currentSource, type Mode, type Source } from './source'

/** 超過這麼久沒有回應就當「連不上」（展示時後端掛了要馬上知道，好切模式）。 */
export const TIMEOUT_MS = 10_000

export type Timing = {
  method: string
  /** 填好參數的路徑（不含 base，不洩漏後端網址） */
  path: string
  mode: Mode
  /** HTTP 狀態碼；連不上是 null */
  status: number | null
  ok: boolean
  ms: number
  at: number
}

const MAX_TIMINGS = 200
const timings: Timing[] = []

/** 每次請求花幾毫秒（最近 200 筆，舊的在前）；給 D8b2 的耗時面板。 */
export function getTimings(): Timing[] {
  return [...timings]
}

function record(t: Timing) {
  timings.push(t)
  if (timings.length > MAX_TIMINGS) timings.shift()
}

type Params = Record<string, string | number>
type Query = Record<string, string | number | boolean | undefined>
export type RequestOptions = { params?: Params; query?: Query; signal?: AbortSignal; timeoutMs?: number }

function buildPath(template: string, params: Params = {}, query: Query = {}): string {
  const path = template.replace(/\{(\w+)\}/g, (_, name: string) => {
    const value = params[name]
    if (value === undefined) throw new Error(`${template} 少了路徑參數 ${name}`)
    return encodeURIComponent(String(value))
  })
  const qs = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) if (value !== undefined) qs.set(key, String(value))
  const search = qs.toString() // 不用 qs.size：iOS 16（Safari 17 以前）沒有
  return search ? `${path}?${search}` : path
}

/** 狀態碼＋body 文字 → 合格資料，或丟 ApiError／ContractError（fetch 與 XHR 共用）。 */
function settle<T>(ep: ResolvedEndpoint, status: number, text: string): T {
  let data: unknown
  try {
    data = JSON.parse(text)
  } catch {
    data = undefined
  }
  if (status < 200 || status > 299) {
    const err = ErrorResponse.safeParse(data)
    if (err.success) throw new ApiError(err.data.error.code, err.data.error.message, status)
    throw new ApiError(`http_${status}`, `HTTP ${status}`, status)
  }
  if (data === undefined) throw new ContractError(ep.schemaName, ['回應不是 JSON'])
  return checkResponse<T>(ep, status, data)
}

async function request<T>(method: 'GET' | 'POST' | 'PUT', template: string, opts: RequestOptions & { body?: unknown }): Promise<T> {
  opts.signal?.throwIfAborted()
  const ep = findEndpoint(method, template)
  const source = currentSource()
  const path = buildPath(template, opts.params, opts.query)
  const url = source.base() + path
  const headers: Record<string, string> = { Accept: 'application/json', ...source.headers() }
  let body: BodyInit | undefined
  if (opts.body instanceof FormData) body = opts.body
  else if (opts.body !== undefined) {
    body = JSON.stringify(opts.body)
    headers['Content-Type'] = 'application/json'
  }

  const timeoutMs = opts.timeoutMs ?? TIMEOUT_MS
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), timeoutMs)
  const cancel = () => ctl.abort()
  opts.signal?.addEventListener('abort', cancel)
  const started = performance.now()
  let status: number | null = null
  let ok = false
  try {
    let text: string
    try {
      const res = await (source.fetch ?? fetch)(url, { method, headers, body, signal: ctl.signal })
      status = res.status
      text = await res.text()
    } catch (cause) {
      if (opts.signal?.aborted) throw cause // 呼叫的人自己取消，不算連不上
      const why = ctl.signal.aborted ? `超過 ${timeoutMs / 1000} 秒沒回應` : '網路錯誤'
      throw new ApiError('unreachable', `連不上：${method} ${url}（${source.mode}，${why}）`, null, { cause })
    }
    const result = settle<T>(ep, status, text)
    ok = true
    return result
  } finally {
    clearTimeout(timer)
    opts.signal?.removeEventListener('abort', cancel)
    record({ method, path, mode: source.mode, status, ok, ms: performance.now() - started, at: Date.now() })
  }
}

/**
 * 打合約裡的端點，路徑用合約的樣板：`api.get('/api/jobs/{job_id}', { params: { job_id } })`。
 * 回應一律照合約驗過才回；T 只是給畫面的型別，驗證看的是合約的 schema。
 */
export const api = {
  get: <T = unknown>(path: string, opts: RequestOptions = {}) => request<T>('GET', path, opts),
  post: <T = unknown>(path: string, opts: RequestOptions & { body?: unknown } = {}) => request<T>('POST', path, opts),
  put: <T = unknown>(path: string, opts: RequestOptions & { body?: unknown } = {}) => request<T>('PUT', path, opts),
}

/**
 * 取一個不是 JSON 的檔（例：關鍵幀 JPEG），帶這個來源的守門標頭，回 Blob。`<img src>` 帶不了 Authorization：
 * 真後端要示範碼的圖用這個取，再轉成 object URL（PM 第 3 輪第 2 項）。回應不是 JSON，不照合約驗；
 * 失敗丟 ApiError（代碼照合約的錯誤格式；連不上是 unreachable）。path 不含 base；source 沒給用目前的模式。
 */
export async function getBlob(path: string, opts: { signal?: AbortSignal; timeoutMs?: number; source?: Source } = {}): Promise<Blob> {
  opts.signal?.throwIfAborted()
  const source = opts.source ?? currentSource()
  const url = source.base() + path
  const timeoutMs = opts.timeoutMs ?? TIMEOUT_MS
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), timeoutMs)
  const cancel = () => ctl.abort()
  opts.signal?.addEventListener('abort', cancel)
  const started = performance.now()
  let status: number | null = null
  let ok = false
  try {
    let res: Response
    try {
      res = await (source.fetch ?? fetch)(url, { method: 'GET', headers: source.headers(), signal: ctl.signal })
      status = res.status
    } catch (cause) {
      if (opts.signal?.aborted) throw cause // 呼叫的人自己取消，不算連不上
      const why = ctl.signal.aborted ? `超過 ${timeoutMs / 1000} 秒沒回應` : '網路錯誤'
      throw new ApiError('unreachable', `連不上：GET ${url}（${source.mode}，${why}）`, null, { cause })
    }
    if (!res.ok) {
      let data: unknown
      try {
        data = JSON.parse(await res.text())
      } catch {
        data = undefined
      }
      const err = ErrorResponse.safeParse(data)
      if (err.success) throw new ApiError(err.data.error.code, err.data.error.message, res.status)
      throw new ApiError(`http_${res.status}`, `HTTP ${res.status}`, res.status)
    }
    const blob = await res.blob()
    ok = true
    return blob
  } finally {
    clearTimeout(timer)
    opts.signal?.removeEventListener('abort', cancel)
    record({ method: 'GET', path, mode: source.mode, status, ok, ms: performance.now() - started, at: Date.now() })
  }
}

/** POST /api/jobs 的欄位（影片另外傳）；鍵名只能是合約 UPLOAD_FIELDS 裡有的。 */
export type UploadFields = Pick<
  { exercise: string; user_id: string; lang?: Lang; consent_cloud?: boolean; compare?: boolean },
  Exclude<keyof typeof UPLOAD_FIELDS, 'video'>
>

/**
 * 上傳影片並建立分析工作。用 XHR（fetch 沒有上傳進度）；onProgress 收 0～1。
 * 連續 TIMEOUT_MS 沒有任何進度就中止，丟 unreachable（後端在 TCP 層連不上時，瀏覽器要很久才報錯）。
 * 不走網路的來源（有 Source.fetch）沒有上傳進度，完成時回報 1。
 */
export async function uploadWithProgress(
  file: Blob,
  fields: UploadFields,
  onProgress: (fraction: number) => void,
  signal?: AbortSignal,
): Promise<z.output<typeof JobCreated>> {
  signal?.throwIfAborted()
  const template = '/api/jobs'
  const ep = findEndpoint('POST', template)
  const source = currentSource()
  const form = new FormData()
  form.append('video', file)
  for (const [key, value] of Object.entries(fields)) if (value !== undefined) form.append(key, String(value))
  if (source.fetch)
    return request<z.output<typeof JobCreated>>('POST', template, { body: form, signal }).then((r) => {
      onProgress(1)
      return r
    })

  const url = source.base() + template
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    const started = performance.now()
    let idle: ReturnType<typeof setTimeout> | undefined
    let stalled = false
    const cancel = () => xhr.abort()
    /** 有進度就重新計時；TIMEOUT_MS 都沒動靜就中止。 */
    const keepAlive = () => {
      clearTimeout(idle)
      idle = setTimeout(() => {
        stalled = true
        xhr.abort()
      }, TIMEOUT_MS)
    }
    const done = (status: number | null, ok: boolean) => {
      clearTimeout(idle)
      signal?.removeEventListener('abort', cancel)
      record({ method: 'POST', path: template, mode: source.mode, status, ok, ms: performance.now() - started, at: Date.now() })
    }
    xhr.open('POST', url)
    for (const [key, value] of Object.entries({ Accept: 'application/json', ...source.headers() }))
      xhr.setRequestHeader(key, value)
    xhr.upload.onprogress = (e) => {
      keepAlive()
      if (e.lengthComputable && e.total > 0) onProgress(e.loaded / e.total)
    }
    xhr.onprogress = keepAlive // 回應下載中也算有動靜
    xhr.onload = () => {
      try {
        const result = settle<z.output<typeof JobCreated>>(ep, xhr.status, xhr.responseText)
        done(xhr.status, true)
        onProgress(1)
        resolve(result)
      } catch (error) {
        done(xhr.status, false)
        reject(error)
      }
    }
    xhr.onerror = () => {
      done(null, false)
      reject(new ApiError('unreachable', `連不上：POST ${url}（${source.mode}，上傳中斷）`))
    }
    xhr.onabort = () => {
      done(null, false)
      reject(
        stalled
          ? new ApiError('unreachable', `連不上：POST ${url}（${source.mode}，超過 ${TIMEOUT_MS / 1000} 秒沒有進度）`)
          : new DOMException('上傳已取消', 'AbortError'),
      )
    }
    signal?.addEventListener('abort', cancel, { once: true })
    xhr.send(form)
    keepAlive()
  })
}
