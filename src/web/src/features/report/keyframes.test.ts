import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { getBlob, getTimings } from '@/lib/api/client'
import { ApiError } from '@/lib/api/errors'
import type { Source } from '@/lib/api/source'
import { createKeyframeLoader, keyframePath } from './keyframes'

// PM 第 3 輪第 2 項：真後端的關鍵幀端點要示範碼，<img src> 帶不了 Authorization，三張都 401。
// 修法：有守門標頭時帶標頭 fetch、轉成 object URL；端點本身不放寬（後端測試另外鎖住）。

const PI = 'https://pi.example.test'
const live: Source = { mode: 'live', base: () => PI, headers: () => ({ Authorization: 'Bearer demo-code' }) }
const open: Source = { mode: 'mock', base: () => '', headers: () => ({}) }
const jpeg = () => new Response(new Blob([new Uint8Array([0xff, 0xd8, 0xff, 0xd9])], { type: 'image/jpeg' }), { status: 200 })

const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>()
let made: string[]
let revoked: string[]

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
  made = []
  revoked = []
  let n = 0
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => {
    const u = `blob:test/${++n}`
    made.push(u)
    return u
  })
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation((u: string) => void revoked.push(u))
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('關鍵幀的圖：真後端帶示範碼取圖，轉成 object URL', () => {
  it('路徑照合約：session_id、keyframe_id 編碼過', () => {
    expect(keyframePath('live-20261213T114147-132a', 'rep1_bottom')).toBe('/api/sessions/live-20261213T114147-132a/keyframes/rep1_bottom')
    expect(keyframePath('a/b', 'c d')).toBe('/api/sessions/a%2Fb/keyframes/c%20d')
  })

  it('有守門標頭：帶 Authorization 取圖，回 object URL；同一張只取一次', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(jpeg()))
    const loader = createKeyframeLoader('live-x', { source: live })
    const [a, b] = await Promise.all([loader.load('rep1_bottom'), loader.load('rep1_bottom')])
    expect(a).toBe('blob:test/1')
    expect(b).toBe(a)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe(`${PI}/api/sessions/live-x/keyframes/rep1_bottom`)
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer demo-code')
    expect(init.method).toBe('GET')
  })

  it('沒有守門標頭（範例資料、重播、後端開放）：直接用網址，不另外取', async () => {
    const loader = createKeyframeLoader('demo-bicep-0001', { source: open })
    await expect(loader.load('rep2_top')).resolves.toBe('/api/sessions/demo-bicep-0001/keyframes/rep2_top')
    expect(fetchMock).not.toHaveBeenCalled()
    expect(made).toEqual([])
  })

  it('取不到（401、404）：丟 ApiError，下次再要會重取', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ error: { code: 'unauthorized', message: 'missing demo code' } }), { status: 401 }))
    const loader = createKeyframeLoader('live-x', { source: live })
    const err = await loader.load('rep1_mid').catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({ code: 'unauthorized', status: 401 })
    fetchMock.mockResolvedValueOnce(jpeg())
    await expect(loader.load('rep1_mid')).resolves.toBe('blob:test/1')
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('離開畫面（dispose）：收掉做過的 object URL；之後回來的不留，之後再要照樣取得到', async () => {
    let finish!: (r: Response) => void
    fetchMock.mockResolvedValueOnce(jpeg()).mockReturnValueOnce(new Promise((r) => (finish = r)))
    const loader = createKeyframeLoader('live-x', { source: live })
    const first = await loader.load('rep1_top')
    const late = loader.load('rep2_top').catch((e: unknown) => e)
    const signal = fetchMock.mock.calls[1]![1].signal!
    loader.dispose()
    expect(revoked).toEqual([first])
    expect(signal.aborted).toBe(true)
    finish(jpeg())
    expect(await late).toMatchObject({ name: 'AbortError' })
    expect(made.filter((u) => !revoked.includes(u))).toEqual([])
    fetchMock.mockResolvedValueOnce(jpeg())
    const again = await loader.load('rep1_top')
    expect(again).not.toBe(first)
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })
})

describe('getBlob：不是 JSON 的檔，帶這個來源的守門標頭', () => {
  it('回 Blob、記耗時；連不上丟 unreachable', async () => {
    fetchMock.mockResolvedValueOnce(jpeg())
    const blob = await getBlob('/api/sessions/s/keyframes/rep1_top', { source: live })
    expect(blob.type).toBe('image/jpeg')
    expect(blob.size).toBe(4)
    expect(getTimings().at(-1)).toMatchObject({ method: 'GET', path: '/api/sessions/s/keyframes/rep1_top', mode: 'live', status: 200, ok: true })
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await expect(getBlob('/api/sessions/s/keyframes/rep1_top', { source: live })).rejects.toMatchObject({ code: 'unreachable', status: null })
  })
})
