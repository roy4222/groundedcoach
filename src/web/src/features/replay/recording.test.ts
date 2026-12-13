import { describe, expect, it } from 'vitest'
import { checkManifest, LIVE_SOURCE, pickResponse, uploadTime, type Manifest } from './recording'

const job = '/api/jobs/job_1'
const base = (): Manifest => ({
  format: 1,
  source: LIVE_SOURCE,
  recorded_at: '2026-12-11T03:41:12.000Z',
  backend_commit: 'abc1234',
  exercise: 'bicep_curl',
  job_id: 'job_1',
  session_id: 's_1',
  redactions: [],
  media: [],
  responses: [
    { method: 'GET', path: '/api/health', status: 200, t_ms: 10, file: 'responses/000.json' },
    { method: 'POST', path: '/api/jobs', status: 202, t_ms: 100, file: 'responses/001.json' },
    { method: 'GET', path: job, status: 200, t_ms: 300, file: 'responses/002.json' },
    { method: 'GET', path: job, status: 200, t_ms: 1300, file: 'responses/003.json' },
    { method: 'GET', path: job, status: 200, t_ms: 2300, file: 'responses/004.json' },
    { method: 'GET', path: `${job}/events?after=0`, status: 200, t_ms: 2400, file: 'responses/005.json' },
  ],
})

describe('checkManifest', () => {
  it('真後端錄的紀錄載得進去', () => {
    expect(checkManifest(base())).toEqual({ ok: true, manifest: base() })
  })
  it.each([['mock'], ['mock-fixture'], [undefined]])('source 是 %s 就拒絕，原因寫出來', (source) => {
    const r = checkManifest({ ...base(), source })
    expect(r.ok).toBe(false)
    expect(!r.ok && r.reason).toContain(LIVE_SOURCE)
  })
  it('只錄了報告、沒錄進度就拒絕', () => {
    const m = base()
    m.responses = m.responses.filter((r) => r.path !== job)
    const r = checkManifest(m)
    expect(!r.ok && r.reason).toMatch(/no progress/)
  })
  it('沒有上傳就拒絕', () => {
    const m = base()
    m.responses = m.responses.filter((r) => r.method !== 'POST')
    expect(checkManifest(m).ok).toBe(false)
  })
  it('格式不對（多了欄位、檔名跑出 responses/）就拒絕', () => {
    expect(checkManifest({ ...base(), extra: 1 }).ok).toBe(false)
    const m = base()
    m.responses[0].file = '../secret.json'
    expect(checkManifest(m).ok).toBe(false)
  })
})

describe('pickResponse：照原本的間隔', () => {
  const m = base()
  it('還沒到第一筆時回第一筆，之後回最後一筆 t_ms ≤ 現在的', () => {
    expect(pickResponse(m, 'GET', job, 0)?.file).toBe('responses/002.json')
    expect(pickResponse(m, 'GET', job, 1299)?.file).toBe('responses/002.json')
    expect(pickResponse(m, 'GET', job, 1300)?.file).toBe('responses/003.json')
    expect(pickResponse(m, 'GET', job, Number.POSITIVE_INFINITY)?.file).toBe('responses/004.json')
  })
  it('查詢字串不同時退回只比路徑；方法要一樣；沒錄到回 null', () => {
    expect(pickResponse(m, 'GET', `${job}/events?after=3`, 9999)?.file).toBe('responses/005.json')
    expect(pickResponse(m, 'POST', job, 9999)).toBeNull()
    expect(pickResponse(m, 'GET', '/api/limits', 9999)).toBeNull()
  })
  it('重播從上傳那一刻開始算', () => {
    expect(uploadTime(m)).toBe(100)
  })
})
