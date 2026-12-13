/// <reference lib="dom" />
import { expect, test, type Page } from '@playwright/test'
import { collectErrors, makeData, type Data } from './analysis.fixtures.ts'

/**
 * ROY-619 PM 第 3 輪第 2、3 項：伺服器串流（/stream）出的報告。這類 session 沒有影片（media.video_url 是 null），
 * 報告頁退回「骨架動畫＋這一下的關鍵幀」。
 * - 真後端的關鍵幀端點要示範碼；`<img src>` 帶不了 Authorization，三張都 401（第 2 項）。
 * - 即時引擎的第 1 下從第一個看得到人的幀開始，session 的時間取到毫秒、series 取到 0.1 毫秒：
 *   一打開停在第 1 下開始（0.601），比第一個看得到的幀（0.6014）早一點點，骨架就沒畫（第 3 項）。
 * 這支用自己的假後端：設定切到真後端、apiBase 指到不存在的位址（每個請求都被這裡接走），
 * 每個 /api/ 請求都要帶示範碼，沒帶回 401（和真後端的守門一樣）。資料是合約範例改成即時引擎的樣子（liveShaped）。
 */

const API = 'http://127.0.0.1:9'
const CODE = 'e2e-demo-code'
const SID = 'live-20261213T114147-132a'
const CORS = {
  'access-control-allow-origin': '*',
  'access-control-allow-methods': 'GET, POST, PUT, DELETE, OPTIONS',
  'access-control-allow-headers': 'authorization, content-type',
}
const KEYFRAME_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="64"><rect width="48" height="64" fill="#8a9"/></svg>'

/* eslint-disable @typescript-eslint/no-explicit-any -- 範例檔是任意 JSON，測試會隨意改 */

/**
 * 合約範例改成即時引擎存的樣子：沒有影片、來源是 live；第 1 下開始以前沒抓到人（17 點全 0、都不在畫面內）；
 * 第一個看得到人的幀比第 1 下的開始時間晚 0.4 毫秒（session 取到毫秒、series 取到 0.1 毫秒，重現資料就是這樣）。
 */
function liveShaped(): { data: Data; firstSeen: number } {
  const data = makeData()
  const { session, series, report } = data
  for (const x of [session, series, report]) x.session_id = SID
  session.source = { type: 'live', path_or_url: null, license: null }
  session.media = { video_url: null, expires_at: null }
  const start = series.reps.find((r: any) => r.rep === 1).t_start
  const i = series.frames.findIndex((f: any) => f.t_sec === start)
  expect(i, '範例檔第 1 下的開始時間剛好是一幀').toBeGreaterThan(1)
  const names = Object.keys(series.frames[0].angles)
  series.frames.forEach((f: any, k: number) => {
    if (k >= i) return
    f.kp = Array.from({ length: 17 }, () => [0, 0, 0])
    f.in_frame = Array.from({ length: 17 }, () => false)
    f.angles = Object.fromEntries(names.map((n) => [n, null]))
    f.counter_value = null
    delete f.phase
  })
  const firstSeen = Number((start + 0.0004).toFixed(4))
  series.frames[i].t_sec = firstSeen
  return { data, firstSeen }
}

type Seen = { keyframes: { path: string; auth: string | null }[]; unauthorized: string[] }

async function fakeBackend(page: Page, data: Data, lang: 'zh' | 'en'): Promise<Seen> {
  const seen: Seen = { keyframes: [], unauthorized: [] }
  const settings = { mode: 'live', apiBase: API, accessCode: CODE, lang }
  await page.addInitScript((s) => {
    for (const [k, v] of Object.entries(s)) localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
  }, settings)
  const base = `/api/sessions/${SID}`
  await page.route(`${API}/**`, async (route) => {
    const req = route.request()
    if (req.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: CORS })
    const path = new URL(req.url()).pathname
    const json = (status: number, body: unknown) => route.fulfill({ status, headers: CORS, contentType: 'application/json', body: JSON.stringify(body) })
    const auth = (await req.allHeaders()).authorization ?? null
    if (path.startsWith(`${base}/keyframes/`)) seen.keyframes.push({ path, auth })
    if (path !== '/api/health' && auth !== `Bearer ${CODE}`) {
      seen.unauthorized.push(path)
      return json(401, { error: { code: 'unauthorized', message: 'missing or wrong demo code' } })
    }
    if (path === '/api/health') return json(200, { status: 'ok' })
    if (path === '/api/exercises') return json(200, data.catalog)
    if (path === base) return json(200, data.session)
    if (path === `${base}/series`) return json(200, data.series)
    if (path === `${base}/report`) return json(200, data.report)
    if (/^\/api\/jobs\/[^/]+\/mcp$/.test(path)) return json(200, data.mcp)
    if (path.startsWith(`${base}/keyframes/`)) return route.fulfill({ status: 200, headers: { ...CORS, 'content-type': 'image/svg+xml' }, body: KEYFRAME_SVG })
    return json(404, { error: { code: 'not_found', message: `e2e 假後端沒有 ${path}` } })
  })
  return seen
}

const drawn = async (page: Page) =>
  JSON.parse((await page.getByTestId('overlay').getAttribute('data-drawn')) ?? '{}') as Record<string, Record<string, unknown>>

/** 這一下的關鍵幀：每張有沒有真的載入（naturalWidth > 0）。 */
const keyframesLoaded = (page: Page) =>
  page
    .getByTestId('keyframes')
    .getByRole('img')
    .evaluateAll((imgs) => imgs.map((img) => (img as HTMLImageElement).complete && (img as HTMLImageElement).naturalWidth > 0))

const playheadT = (page: Page) => page.getByTestId('video-stage').evaluate((el) => Number((el as HTMLElement).dataset.t))

test.describe('1440×900', () => {
  test.use({ viewport: { width: 1440, height: 900 } })

  test('中文：串流的報告一打開就有骨架、三張關鍵幀都看得到（帶示範碼取圖）、按播放骨架會動', async ({ page }, info) => {
    const { data, firstSeen } = liveShaped()
    const errors = collectErrors(page)
    const seen = await fakeBackend(page, data, 'zh')
    await page.goto(`/report/${SID}`)
    await expect(page.getByTestId('analysis')).toBeVisible()
    await expect(page.getByTestId('no-video')).toHaveText('影片不在這台裝置上，改顯示骨架動畫與關鍵幀。')
    await expect(page.getByTestId('video-stage')).toHaveAttribute('data-source', 'none')

    // 第 3 項：一打開停在第 1 下開始（比第一個看得到的幀早 0.4 毫秒），骨架照樣畫出來
    const start = data.session.reps.find((r: any) => r.rep === 1).t_start
    expect(firstSeen - start).toBeCloseTo(0.0004, 6)
    await expect.poll(() => playheadT(page)).toBeCloseTo(start, 3)
    await expect.poll(async () => Object.keys((await drawn(page)).skeleton ?? {}).length, '一打開就畫出骨架').toBeGreaterThanOrEqual(10)

    // 第 2 項：三張關鍵幀都載入，每個取圖請求都帶示範碼，沒有一個 401
    await expect(page.getByTestId('keyframes').getByRole('img')).toHaveCount(3)
    await expect.poll(() => keyframesLoaded(page), '三張關鍵幀都看得到').toEqual([true, true, true])
    expect(seen.keyframes.length).toBeGreaterThanOrEqual(3)
    for (const k of seen.keyframes) expect(k.auth, `${k.path} 要帶示範碼`).toBe(`Bearer ${CODE}`)
    expect(seen.unauthorized).toEqual([])
    await page.screenshot({ path: info.outputPath('stream-report-zh-1440.png') })

    // 骨架動畫：按播放，時間往前走、畫的位置會變；換到下一下，關鍵幀換成那一下的三張
    const before = JSON.stringify((await drawn(page)).skeleton)
    const t0 = await playheadT(page)
    await page.getByRole('button', { name: '播放' }).click()
    await expect.poll(() => playheadT(page)).toBeGreaterThan(t0 + 0.4)
    await expect.poll(async () => JSON.stringify((await drawn(page)).skeleton)).not.toBe(before)
    await page.getByRole('button', { name: '暫停' }).click()
    await page.getByRole('button', { name: '下一下' }).click()
    await expect.poll(() => page.getByTestId('keyframes').getByRole('img').evaluateAll((imgs) => imgs.map((i) => i.getAttribute('alt')))).toHaveLength(3)
    await expect.poll(() => keyframesLoaded(page)).toEqual([true, true, true])
    // 舞台取了第 1、2 下的關鍵幀；總結頁的「做得好／要改」卡片（ROY-782）也取它們那一下的圖，一樣每張都帶示範碼
    const reps = new Set(seen.keyframes.map((k) => k.path.split('/').pop()!.split('_')[0]))
    expect(reps.has('rep1') && reps.has('rep2'), [...reps].join(',')).toBe(true)
    for (const k of seen.keyframes) expect(k.auth, `${k.path} 要帶示範碼`).toBe(`Bearer ${CODE}`)
    expect(seen.unauthorized).toEqual([])
    expect(errors).toEqual([])
  })
})

test('離開報告頁：取圖用的 object URL 都收掉', async ({ page }) => {
  const { data } = liveShaped()
  await fakeBackend(page, data, 'en')
  await page.addInitScript(() => {
    const w = window as unknown as { gcUrls: { made: string[]; revoked: string[] } }
    w.gcUrls = { made: [], revoked: [] }
    const create = URL.createObjectURL.bind(URL)
    const revoke = URL.revokeObjectURL.bind(URL)
    URL.createObjectURL = (o: Blob | MediaSource) => {
      const u = create(o)
      w.gcUrls.made.push(u)
      return u
    }
    URL.revokeObjectURL = (u: string) => {
      w.gcUrls.revoked.push(u)
      revoke(u)
    }
  })
  await page.goto(`/report/${SID}`)
  await expect.poll(() => keyframesLoaded(page)).toEqual([true, true, true])
  const made = await page.evaluate(() => (window as unknown as { gcUrls: { made: string[] } }).gcUrls.made)
  expect(made.length).toBeGreaterThanOrEqual(3)
  await page.getByRole('link', { name: /history|紀錄/i }).first().click()
  await expect(page.getByTestId('analysis')).toHaveCount(0)
  const urls = await page.evaluate(() => (window as unknown as { gcUrls: { made: string[]; revoked: string[] } }).gcUrls)
  for (const u of made) expect(urls.revoked, `${u} 要收掉`).toContain(u)
})
