import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { on } from '@/lib/events'
import { setSetting } from '@/lib/settings'
import { api, getTimings, TIMEOUT_MS, uploadWithProgress } from './client'
import { collectEndpoints } from './contract'
import { ApiError, ContractError } from './errors'
import { availableModes, collectSources, sourceFor } from './source'
import { pollJob } from './useJob'

// 合約的範例檔（C1 #13），一個字都不改，直接當後端回應。
const jobFixtures = import.meta.glob<unknown>('../../../../../contracts/fixtures/job/*.json', {
  eager: true,
  import: 'default',
})
function fixture(name: string): Record<string, unknown> {
  const key = Object.keys(jobFixtures).find((k) => k.endsWith(`/job/${name}`))
  if (!key) throw new Error(`找不到範例檔 ${name}`)
  return structuredClone(jobFixtures[key]) as Record<string, unknown>
}

const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>()
const respond = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }))
const PI = 'https://pi.example.test'

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
  setSetting('mode', 'mock')
  setSetting('apiBase', PI)
  setSetting('accessCode', 'demo-code')
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const getJob = (job_id = 'job_1') => api.get('/api/jobs/{job_id}', { params: { job_id } })

describe('守門：回應照合約驗過才交給畫面', () => {
  it('少了 state 的 job：丟出帶 schema 名與欄位路徑的錯誤，不把資料交出去', async () => {
    const bad = fixture('done.json')
    delete bad.state
    fetchMock.mockReturnValue(respond(bad))
    const error = await getJob().then(
      (data) => ({ leaked: data }),
      (e: unknown) => e,
    )
    expect(error).toBeInstanceOf(ContractError)
    expect(error).toMatchObject({ schema: 'JobStatus' })
    expect((error as ContractError).issues.some((i) => i.startsWith('$.state:'))).toBe(true)
    expect((error as Error).message).toMatch(/JobStatus.*\$\.state/)
    console.info('[壞資料的錯誤訊息]', (error as Error).message)
  })

  it.each(['queued.json', 'running_judge.json', 'done.json', 'failed.json'])('合約範例 %s 通過', async (name) => {
    fetchMock.mockReturnValue(respond(fixture(name)))
    await expect(getJob()).resolves.toEqual(fixture(name))
  })

  it('事件清單範例通過；壞事件（seq 不連續）被擋', async () => {
    const events = fixture('events.json') as unknown as unknown[]
    fetchMock.mockReturnValue(respond(events))
    const ok = await api.get('/api/jobs/{job_id}/events', { params: { job_id: 'job_1' }, query: { after: 0 } })
    expect(ok).toEqual(events)
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/jobs/job_1/events?after=0')

    const gap = structuredClone(events) as { seq: number }[]
    gap[1]!.seq += 5
    fetchMock.mockReturnValue(respond(gap))
    await expect(api.get('/api/jobs/{job_id}/events', { params: { job_id: 'job_1' } })).rejects.toThrow(
      /ProgressEventList.*\$\[1\]\.seq/,
    )
  })

  it('瀏覽器沒有 URLSearchParams.size（iOS 16）時，查詢字串照樣帶上', async () => {
    const size = Object.getOwnPropertyDescriptor(URLSearchParams.prototype, 'size')
    Object.defineProperty(URLSearchParams.prototype, 'size', { configurable: true, get: () => undefined })
    try {
      fetchMock.mockReturnValue(respond(fixture('events.json')))
      await api.get('/api/jobs/{job_id}/events', { params: { job_id: 'job_1' }, query: { after: 3 } })
      expect(fetchMock.mock.calls[0]![0]).toBe('/api/jobs/job_1/events?after=3')
    } finally {
      if (size) Object.defineProperty(URLSearchParams.prototype, 'size', size)
    }
  })

  it('狀態碼跟合約不同也算不合（POST /api/jobs 要 202）', async () => {
    fetchMock.mockReturnValue(respond(fixture('created.json'), 200))
    await expect(api.post('/api/jobs', { body: {} })).rejects.toThrow(/JobCreated.*202/)
  })

  it('後端回錯誤格式：ApiError 帶錯誤碼與狀態碼', async () => {
    fetchMock.mockReturnValue(respond(fixture('error_not_found.json'), 404))
    await expect(getJob()).rejects.toMatchObject({ name: 'ApiError', status: 404 })
  })

  it('合約沒有的端點直接丟錯（不打網路）', async () => {
    await expect(api.get('/api/nope')).rejects.toThrow('合約沒有這個端點：GET /api/nope')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('合約模組的回應 schema 不存在：建端點表時就丟錯', () => {
    const broken = {
      schemas: {},
      endpoints: [{ method: 'GET' as const, path: '/api/x', status: 200, response: 'Missing', fixtures: [] }],
    }
    expect(() => collectEndpoints({ 'x.ts': broken })).toThrow('GET /api/x 的回應 Missing 不在 schemas 裡')

    const ok = { ...broken, schemas: { Missing: {} as never } }
    expect(() => collectEndpoints({ 'a.ts': ok, 'b.ts': ok })).toThrow('b.ts：GET /api/x 在別的合約檔已經定義過')
  })

  it('呼叫前就取消的請求不打網路；上傳出錯是 reject（不是同步丟錯）', async () => {
    const ctl = new AbortController()
    ctl.abort()
    await expect(api.get('/api/jobs/{job_id}', { params: { job_id: 'x' }, signal: ctl.signal })).rejects.toThrow()
    expect(fetchMock).not.toHaveBeenCalled()

    // 這一行如果同步丟錯，測試直接失敗；要的是回一個 reject 的 Promise
    const pending = uploadWithProgress(new Blob(['x']), { exercise: 'bicep_curl', user_id: 'demo_novice' }, () => {}, ctl.signal)
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  })
})

describe('資料來源：切 mode 就換 base 與標頭', () => {
  it('mock、live 都有；同一個呼叫打到不同的 base；live 帶守門標頭、mock 不帶', async () => {
    // 只要求本票做的兩個在；之後新增來源檔（例：replay）不影響這條
    expect(availableModes()).toEqual(expect.arrayContaining(['mock', 'live']))
    fetchMock.mockImplementation(() => respond(fixture('queued.json')))

    await getJob('abc')
    setSetting('mode', 'live')
    await getJob('abc')

    const [[mockUrl, mockInit], [liveUrl, liveInit]] = fetchMock.mock.calls as [string, RequestInit][]
    expect(mockUrl).toBe('/api/jobs/abc')
    expect(liveUrl).toBe(`${PI}/api/jobs/abc`)
    expect(mockInit.headers).not.toHaveProperty('Authorization')
    expect(liveInit.headers).toHaveProperty('Authorization', 'Bearer demo-code')
  })

  it('來源表裡沒有的模式：丟 no_source（用自己建的表，不依賴 sources/ 底下實際有哪些檔）', () => {
    const src = (mode: 'mock' | 'live') => ({ mode, base: () => '', headers: () => ({}) })
    const table = collectSources({ 'mock.ts': src('mock'), 'live.ts': src('live') })
    expect(sourceFor(table, 'live').mode).toBe('live')
    let error: unknown
    try {
      sourceFor(table, 'replay')
    } catch (e) {
      error = e
    }
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ code: 'no_source', message: expect.stringContaining('沒有 replay 模式的資料來源') })
  })

  it('來源檔格式錯或模式重複：註冊時就丟錯', () => {
    const src = { mode: 'mock' as const, base: () => '', headers: () => ({}) }
    expect(() => collectSources({ 'a.ts': src, 'b.ts': src })).toThrow('mode mock 已經有來源了')
    expect(() => collectSources({ 'c.ts': { ...src, mode: 'offline' as never } })).toThrow('預設匯出要是 Source')
  })
})

describe('連不上', () => {
  it(`${TIMEOUT_MS / 1000} 秒沒回應：回報「連不上」`, async () => {
    vi.useFakeTimers()
    setSetting('mode', 'live')
    fetchMock.mockImplementation(
      (_url, init) =>
        new Promise((_resolve, reject) =>
          init.signal!.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))),
        ),
    )
    let settled = false
    const pending = getJob().finally(() => (settled = true))
    const assertion = expect(pending).rejects.toMatchObject({ code: 'unreachable', status: null })

    await vi.advanceTimersByTimeAsync(TIMEOUT_MS - 1)
    expect(settled).toBe(false)
    await vi.advanceTimersByTimeAsync(1)
    await assertion
    await expect(pending).rejects.toThrow(/連不上：GET https:\/\/pi\.example\.test\/api\/jobs\/job_1（live，超過 10 秒沒回應）/)
  })

  it('網路錯誤（DNS、斷線）也是「連不上」', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    await expect(getJob()).rejects.toMatchObject({ code: 'unreachable' })
  })
})

describe('輪詢', () => {
  async function pollUntilEnd(sequence: string[]) {
    vi.useFakeTimers()
    const states = [...sequence]
    fetchMock.mockImplementation(() => respond(fixture(states.length > 1 ? states.shift()! : states[0]!)))
    const updates: string[] = []
    const ended = vi.fn()
    const off = on('job_done', ended)
    const stop = pollJob('job_1', (u) => updates.push(u.job?.state ?? 'error'), 1000)
    await vi.advanceTimersByTimeAsync(10_000)
    stop()
    off()
    return { updates, ended, calls: fetchMock.mock.calls.length }
  }

  it('done 就停，並發 job_done', async () => {
    const { updates, ended, calls } = await pollUntilEnd(['queued.json', 'running_judge.json', 'done.json'])
    expect(updates).toEqual(['queued', 'running', 'done'])
    expect(calls).toBe(3)
    expect(ended).toHaveBeenCalledExactlyOnceWith({ jobId: 'job_1', state: 'done', sessionId: expect.any(String) })
  })

  it('failed 也停', async () => {
    const { updates, ended, calls } = await pollUntilEnd(['queued.json', 'failed.json'])
    expect(updates).toEqual(['queued', 'failed'])
    expect(calls).toBe(2)
    expect(ended).toHaveBeenCalledExactlyOnceWith({ jobId: 'job_1', state: 'failed', sessionId: null })
  })

  it('5xx（例：後端重啟時入口回 502）回報錯誤但繼續輪詢，直到 done', async () => {
    vi.useFakeTimers()
    fetchMock
      .mockReturnValueOnce(Promise.resolve(new Response('<html>Bad Gateway</html>', { status: 502 })))
      .mockImplementation(() => respond(fixture('done.json')))
    const seen: string[] = []
    const stop = pollJob('job_1', (u) => seen.push(u.error ? `${u.error.name}:${(u.error as ApiError).code}` : u.job!.state), 1000)
    await vi.advanceTimersByTimeAsync(10_000)
    stop()
    expect(seen).toEqual(['ApiError:http_502', 'done'])
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('4xx（例：404 找不到工作）就停，不重試', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation(() => respond(fixture('error_not_found.json'), 404))
    const stop = pollJob('job_1', () => {}, 1000)
    await vi.advanceTimersByTimeAsync(10_000)
    stop()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('格式不合就停（不重試壞資料）；連不上則繼續輪詢', async () => {
    vi.useFakeTimers()
    const bad = fixture('queued.json')
    delete bad.state
    fetchMock.mockRejectedValueOnce(new TypeError('offline')).mockImplementation(() => respond(bad))
    const errors: string[] = []
    const stop = pollJob('job_1', (u) => errors.push(u.error?.name ?? 'ok'), 1000)
    await vi.advanceTimersByTimeAsync(10_000)
    stop()
    expect(errors).toEqual(['ApiError', 'ContractError'])
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})

describe('上傳（XHR，有進度）', () => {
  class FakeXHR {
    static last: FakeXHR
    method = ''
    url = ''
    headers: Record<string, string> = {}
    body: FormData | null = null
    status = 0
    responseText = ''
    upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = {
      onprogress: null,
    }
    onload: (() => void) | null = null
    onerror: (() => void) | null = null
    onabort: (() => void) | null = null
    open(method: string, url: string) {
      this.method = method
      this.url = url
    }
    setRequestHeader(key: string, value: string) {
      this.headers[key] = value
    }
    send(body: FormData) {
      this.body = body
      FakeXHR.last = this
    }
    aborted = 0
    abort() {
      this.aborted++
      this.onabort?.()
    }
    reply(status: number, body: unknown) {
      this.status = status
      this.responseText = JSON.stringify(body)
      this.onload?.()
    }
  }

  beforeEach(() => vi.stubGlobal('XMLHttpRequest', FakeXHR))

  it('回報進度、帶合約欄位；live 打後端並帶守門標頭；回應照合約驗', async () => {
    setSetting('mode', 'live')
    const progress: number[] = []
    const pending = uploadWithProgress(
      new Blob(['x']),
      { exercise: 'bicep_curl', user_id: 'demo_novice', compare: true },
      (f) => progress.push(f),
    )
    const xhr = FakeXHR.last
    expect([xhr.method, xhr.url]).toEqual(['POST', `${PI}/api/jobs`])
    expect(xhr.headers).toHaveProperty('Authorization', 'Bearer demo-code')
    expect([...xhr.body!.keys()]).toEqual(['video', 'exercise', 'user_id', 'compare'])
    expect(xhr.body!.get('compare')).toBe('true')

    xhr.upload.onprogress!({ lengthComputable: true, loaded: 50, total: 100 })
    xhr.reply(202, fixture('created.json'))
    await expect(pending).resolves.toEqual(fixture('created.json'))
    expect(progress).toEqual([0.5, 1])
    expect(getTimings().at(-1)).toMatchObject({ method: 'POST', path: '/api/jobs', mode: 'live', status: 202, ok: true })
  })

  it(`${TIMEOUT_MS / 1000} 秒沒有任何進度：中止上傳並回報「連不上」；有進度就重新計時`, async () => {
    vi.useFakeTimers()
    setSetting('mode', 'live')
    let settled = false
    const pending = uploadWithProgress(new Blob(['x']), { exercise: 'bicep_curl', user_id: 'demo_novice' }, () => {})
    pending.catch(() => {}).finally(() => (settled = true))
    const xhr = FakeXHR.last

    await vi.advanceTimersByTimeAsync(TIMEOUT_MS - 1)
    xhr.upload.onprogress!({ lengthComputable: true, loaded: 10, total: 100 })
    await vi.advanceTimersByTimeAsync(TIMEOUT_MS - 1)
    expect(settled).toBe(false)
    expect(xhr.aborted).toBe(0)

    await vi.advanceTimersByTimeAsync(1)
    await expect(pending).rejects.toMatchObject({ name: 'ApiError', code: 'unreachable' })
    await expect(pending).rejects.toThrow(/連不上：POST https:\/\/pi\.example\.test\/api\/jobs（live，超過 10 秒沒有進度）/)
    expect(xhr.aborted).toBe(1)
  })

  it('上傳完成後再取消：不去中止已完成的請求', async () => {
    const ctl = new AbortController()
    const pending = uploadWithProgress(new Blob(['x']), { exercise: 'bicep_curl', user_id: 'demo_novice' }, () => {}, ctl.signal)
    FakeXHR.last.reply(202, fixture('created.json'))
    await pending
    ctl.abort()
    expect(FakeXHR.last.aborted).toBe(0)
  })

  it('回應少了 job_id：丟 ContractError；斷線：連不上', async () => {
    const bad = uploadWithProgress(new Blob(['x']), { exercise: 'bicep_curl', user_id: 'demo_novice' }, () => {})
    expect(FakeXHR.last.url).toBe('/api/jobs')
    expect(FakeXHR.last.headers).not.toHaveProperty('Authorization')
    FakeXHR.last.reply(202, {})
    await expect(bad).rejects.toThrow(/JobCreated.*\$\.job_id/)

    const offline = uploadWithProgress(new Blob(['x']), { exercise: 'bicep_curl', user_id: 'demo_novice' }, () => {})
    FakeXHR.last.onerror!()
    await expect(offline).rejects.toBeInstanceOf(ApiError)
  })
})

describe('耗時紀錄', () => {
  it('每次請求記一筆：方法、填好的路徑（不含後端網址）、模式、狀態碼、毫秒', async () => {
    fetchMock.mockReturnValue(respond(fixture('queued.json')))
    await getJob('t1')
    const last = getTimings().at(-1)!
    expect(last).toMatchObject({ method: 'GET', path: '/api/jobs/t1', mode: 'mock', status: 200, ok: true })
    expect(last.ms).toBeGreaterThanOrEqual(0)
  })
})
