import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { emit } from '@/lib/events'
import { setSetting } from '@/lib/settings'
import { ADVICE_TIMEOUT_MS, clearPlan, planSeconds, planStore, rememberJobSessions, restPlan, sessionForJob } from './advice'

// 休息建議的範例檔（C1c）：秒數、理由一律從這裡讀，測試不寫死。
const fixtures = import.meta.glob<Record<string, unknown>>('../../../../../contracts/fixtures/rest_advice/*.json', {
  eager: true,
  import: 'default',
})
const advice = fixtures['../../../../../contracts/fixtures/rest_advice/bicep_curl.json']! as {
  seconds: number
  reason: { en: string; zh: string }
  basis: { velocity_loss_pct: number | null }
}
const LAST_RESORT_SEC = 90 // 目錄也讀不到時的秒數（呼叫的人給）
const DEFAULT_SEC = 77 // 假的目錄預設值，跟範例檔的建議秒數不同才分得出用了哪個

const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>()
const respond = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }))
const fallback = vi.fn(async () => DEFAULT_SEC)

beforeEach(() => {
  fetchMock.mockReset()
  fallback.mockClear()
  vi.stubGlobal('fetch', fetchMock)
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  setSetting('mode', 'mock')
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('restPlan：倒數開始前先問休息建議', () => {
  it('端點正常：用建議秒數與理由，不讀目錄', async () => {
    fetchMock.mockReturnValue(respond(advice))
    const plan = await restPlan('demo-bicep-0001', fallback, LAST_RESORT_SEC)
    expect(plan).toEqual({
      source: 'advice',
      seconds: advice.seconds,
      reason: advice.reason,
      velocityLossPct: advice.basis.velocity_loss_pct,
    })
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/sessions/demo-bicep-0001/rest')
    expect(fallback).not.toHaveBeenCalled()
  })

  it('端點回 404：退回目錄的預設秒數，標成預設值', async () => {
    fetchMock.mockReturnValue(respond({ error: { code: 'not_found', message: 'no such session' } }, 404))
    await expect(restPlan('demo-bicep-0001', fallback, LAST_RESORT_SEC)).resolves.toEqual({ source: 'default', seconds: DEFAULT_SEC })
    expect(fallback).toHaveBeenCalledOnce()
  })

  it('端點逾時：等到上限就退回預設值，不一直卡著', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation(
      (_url, init) =>
        new Promise((_resolve, reject) =>
          init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))),
        ),
    )
    const pending = restPlan('demo-bicep-0001', fallback, LAST_RESORT_SEC)
    await vi.advanceTimersByTimeAsync(ADVICE_TIMEOUT_MS - 1)
    expect(fallback).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    await expect(pending).resolves.toEqual({ source: 'default', seconds: DEFAULT_SEC })
  })

  it('回應不合合約（少了 basis）：當作沒有建議', async () => {
    const { basis: _drop, ...bad } = advice
    fetchMock.mockReturnValue(respond(bad))
    await expect(restPlan('demo-bicep-0001', fallback, LAST_RESORT_SEC)).resolves.toEqual({ source: 'default', seconds: DEFAULT_SEC })
  })

  it('建議和目錄都讀不到：用寫死的預設秒數，倒數照樣開得起來', async () => {
    fetchMock.mockReturnValue(respond({ error: { code: 'not_found', message: 'x' } }, 404))
    const broken = vi.fn(() => Promise.reject(new Error('catalog down')))
    await expect(restPlan('demo-bicep-0001', broken, LAST_RESORT_SEC)).resolves.toEqual({ source: 'default', seconds: LAST_RESORT_SEC })
  })

  it('還沒有 session（剛錄完、還沒分析）：不打端點，直接用預設值', async () => {
    await expect(restPlan(null, fallback, LAST_RESORT_SEC)).resolves.toEqual({ source: 'default', seconds: DEFAULT_SEC })
    expect(fetchMock).not.toHaveBeenCalled()
  })
})

describe('planSeconds：晚到的舊結果不蓋掉新的', () => {
  it('先按的那次比較晚回來：畫面留著後按的那次', async () => {
    let releaseFirst: (r: Response) => void = () => {}
    fetchMock
      .mockReturnValueOnce(new Promise<Response>((r) => (releaseFirst = r)))
      .mockReturnValueOnce(respond({ ...advice, session_id: 'second', seconds: advice.seconds + 30 }))
    const first = planSeconds('first', fallback, LAST_RESORT_SEC)
    await expect(planSeconds('second', fallback, LAST_RESORT_SEC)).resolves.toBe(advice.seconds + 30)
    releaseFirst(new Response(JSON.stringify({ ...advice, session_id: 'first' }), { status: 200 }))
    await expect(first).resolves.toBe(advice.seconds)
    expect(planStore.get()).toMatchObject({ source: 'advice', seconds: advice.seconds + 30 })
  })

  it('關掉倒數（clearPlan）後才回來的結果作廢', async () => {
    let release: (r: Response) => void = () => {}
    fetchMock.mockReturnValueOnce(new Promise<Response>((r) => (release = r)))
    const pending = planSeconds('late', fallback, LAST_RESORT_SEC)
    clearPlan()
    release(new Response(JSON.stringify(advice), { status: 200 }))
    await pending
    expect(planStore.get()).toBeNull()
  })
})

describe('planStore、job 對 session', () => {
  it('換計畫會通知訂閱的人', () => {
    const listener = vi.fn()
    const off = planStore.subscribe(listener)
    planStore.set({ source: 'default', seconds: DEFAULT_SEC })
    expect(planStore.get()).toEqual({ source: 'default', seconds: DEFAULT_SEC })
    expect(listener).toHaveBeenCalledOnce()
    off()
    planStore.set(null)
    expect(listener).toHaveBeenCalledOnce()
  })

  it('分析結束時記下工作對到的 session；失敗的工作沒有 session', () => {
    const off = rememberJobSessions()
    emit('job_done', { jobId: 'job_a', state: 'done', sessionId: 'sess_a' })
    emit('job_done', { jobId: 'job_b', state: 'failed', sessionId: null })
    expect(sessionForJob('job_a')).toBe('sess_a')
    expect(sessionForJob('job_b')).toBeNull()
    off()
  })
})
