/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page, type WebSocketRoute } from '@playwright/test'

/**
 * ROY-619 伺服器串流頁（mock project）：Chromium 假鏡頭（測試圖樣）＋這個檔自己的假後端：
 * HTTP 用 page.route、WebSocket 用 page.routeWebSocket（不動共用的 mock）。設定切到真後端、apiBase 指到
 * 一個不存在的位址（每個請求都被這裡接走），示範碼用假的，看建場次有帶、結束場次沒帶。
 * 下行事件由測試一則一則送（格式照 contracts/src/live.ts；頁面照合約驗，不合的只記數，最後看 data-invalid 是 0）。
 */

test.use({
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
  permissions: ['camera'],
})

const API = 'http://127.0.0.1:9'
const CODE = 'e2e-demo-code'
const LIVE_ID = 'e2e0live0id0000000000000000000001'
const FIX = join(import.meta.dirname, '../../../contracts/fixtures')
const fixture = (p: string) => JSON.parse(readFileSync(join(FIX, p), 'utf8')) as Record<string, unknown>
/** 合約範例時間軸裡的一則骨架（17 點，大多 score 0.85）。 */
const KP = (JSON.parse(readFileSync(join(FIX, 'live_event/bicep_curl_10reps.json'), 'utf8')) as { type: string; kp?: unknown }[]).find((e) => e.type === 'keypoints')!.kp
const CORS = {
  'access-control-allow-origin': '*',
  'access-control-allow-methods': 'GET, POST, PUT, DELETE, OPTIONS',
  'access-control-allow-headers': 'authorization, content-type',
}

type Backend = {
  posts: { auth: string | null; body: Record<string, unknown> }[]
  deletes: { path: string; auth: string | null }[]
  sockets: WebSocketRoute[]
  frames: { count: number; first: number[]; last: number[] }
  texts: string[]
  /** 送一則下行事件給最新的連線（seq、t 自動編）。 */
  send: (ev: Record<string, unknown>) => void
}

async function fakeBackend(page: Page, settings: Record<string, unknown>): Promise<Backend> {
  let seq = 0
  const b: Backend = {
    posts: [],
    deletes: [],
    sockets: [],
    frames: { count: 0, first: [], last: [] },
    texts: [],
    send: (ev) => {
      seq += 1
      b.sockets.at(-1)!.send(JSON.stringify({ seq, t: seq * 0.1, ...ev }))
    },
  }
  await page.addInitScript((s) => {
    for (const [k, v] of Object.entries(s)) localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
  }, settings)
  await page.route(`${API}/**`, async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (status: number, body: unknown) => route.fulfill({ status, headers: CORS, contentType: 'application/json', body: JSON.stringify(body) })
    if (req.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: CORS })
    if (path === '/api/health') return json(200, fixture('health/ok.json'))
    if (path === '/api/exercises') return json(200, fixture('catalog/exercises.json'))
    const auth = (await req.allHeaders()).authorization ?? null
    if (req.method() === 'POST' && path === '/api/live/sessions') {
      const body = req.postDataJSON() as Record<string, unknown>
      b.posts.push({ auth, body })
      return json(201, { ...fixture('live_event/session_created.json'), live_id: LIVE_ID, exercise: body.exercise, user_id: body.user_id })
    }
    if (req.method() === 'DELETE' && path.startsWith('/api/live/sessions/')) {
      b.deletes.push({ path, auth })
      // 真後端：先在連線上送 closed（stopped）、關 1000，再回結束後的狀態
      if (b.sockets.length) {
        b.send({ type: 'closed', reason: 'stopped' })
        await b.sockets.at(-1)!.close({ code: 1000, reason: 'stopped' })
      }
      return json(200, { ...fixture('live_event/session_closed.json'), live_id: LIVE_ID, transport: 'ws' })
    }
    return json(404, { error: { code: 'not_found', message: 'not in this fake backend' } })
  })
  await page.routeWebSocket(
    (url) => url.host === '127.0.0.1:9' && url.pathname === '/api/live/ws',
    (ws) => {
      expect(new URL(ws.url()).searchParams.get('live_id')).toBe(LIVE_ID)
      b.sockets.push(ws)
      ws.onMessage((m) => {
        if (typeof m === 'string') return void b.texts.push(m)
        b.frames.count += 1
        b.frames.first = [...m.subarray(0, 3)]
        b.frames.last = [...m.subarray(m.length - 2)]
      })
    },
  )
  return b
}

const hello = (more: Record<string, unknown> = {}) => ({ type: 'hello', live_id: LIVE_ID, exercise: 'bicep_curl', transport: 'ws', resumed: false, set: 1, count: 0, schema_version: '1.1', ...more })
const rep = (count: number) => ({ type: 'rep_counted', set: 1, count, timing: null })

/** 骨架畫布上有幾個不透明的像素（沒畫骨架是 0）。 */
const inked = (page: Page) =>
  page.getByTestId('stream-stage').locator('canvas').evaluate((c: HTMLCanvasElement) => {
    const d = c.getContext('2d')!.getImageData(0, 0, c.width, c.height).data
    let n = 0
    for (let i = 3; i < d.length; i += 4) if (d[i] > 0) n++
    return n
  })

/** 記下狀態文字的每次變化（輪詢會漏掉很快的變化）。 */
async function recordStatus(page: Page) {
  await page.getByTestId('stream-status').waitFor()
  await page.evaluate(() => {
    const w = window as unknown as { statusLog: string[] }
    const el = document.querySelector('[data-testid="stream-status"]')!
    w.statusLog = [el.textContent!]
    new MutationObserver(() => w.statusLog.at(-1) !== el.textContent && w.statusLog.push(el.textContent!)).observe(el, { subtree: true, childList: true, characterData: true })
  })
  return () => page.evaluate(() => (window as unknown as { statusLog: string[] }).statusLog)
}

test('中文 390 寬：建場次、送 JPEG、骨架、即時次數、結束這組、看報告、錯誤、卡住、停止', async ({ page }, testInfo) => {
  const be = await fakeBackend(page, { mode: 'live', apiBase: API, accessCode: CODE, lang: 'zh' })
  await page.goto('/stream/bicep_curl')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('伺服器串流')
  await expect(page.getByText('啞鈴彎舉')).toBeVisible()
  await expect(page.getByTestId('stream-pi-note')).toHaveText('Pi 也是用同一個串流介面送畫面。')
  const statusLog = await recordStatus(page)
  await expect(page.getByTestId('stream-status')).toHaveText('還沒開始')

  // 開始：開鏡頭 → POST（帶示範碼）→ WebSocket；hello 前是連線中
  await page.getByRole('button', { name: '開始' }).click()
  await expect(page.getByTestId('stream-status')).toHaveText('連線中')
  await expect.poll(() => be.sockets.length).toBe(1)
  expect(be.posts).toHaveLength(1)
  expect(be.posts[0].auth).toBe(`Bearer ${CODE}`)
  // 建場次帶介面語言：報告照它寫（PM 第 3 輪第 1 項：沒帶時中文介面拿到英文報告）
  expect(be.posts[0].body).toEqual({ exercise: 'bicep_curl', user_id: expect.stringMatching(/^[a-z0-9_-]{3,64}$/), lang: 'zh' })
  expect(be.frames.count, 'hello 前不送畫面').toBe(0)

  be.send(hello())
  await expect(page.getByTestId('stream-status')).toHaveText('即時')
  // 一則二進位＝一張 JPEG（FF D8 FF 開頭、FF D9 結尾），每秒約 10 張
  const t0 = Date.now()
  await expect.poll(() => be.frames.count, { timeout: 10_000 }).toBeGreaterThanOrEqual(10)
  const perSec = be.frames.count / ((Date.now() - t0) / 1000)
  expect(be.frames.first).toEqual([0xff, 0xd8, 0xff])
  expect(be.frames.last).toEqual([0xff, 0xd9])
  expect(perSec, `每秒 ${perSec.toFixed(1)} 張`).toBeLessThan(13)

  // 骨架：收到 keypoints 前畫布是空的，收到後疊上 17 點
  expect(await inked(page)).toBe(0)
  be.send({ type: 'keypoints', kp: KP, timing: null })
  await expect(page.getByTestId('stream-stage')).toHaveAttribute('data-kp', '17')
  await expect.poll(() => inked(page), '骨架畫上去了').toBeGreaterThan(200)

  // 即時次數
  for (const n of [1, 2, 3]) be.send(rep(n))
  await expect(page.getByTestId('stream-count')).toHaveText('3')

  // 不斷線的錯誤
  be.send({ type: 'error', code: 'bad_frame', message: 'binary message is not a JPEG' })
  await expect(page.getByTestId('stream-error')).toHaveText('有一張畫面格式不對，後端丟掉了。')

  // 卡住 → 影格回來（骨架）就回到即時
  be.send({ type: 'stalled', idle_sec: 3 })
  await expect(page.getByTestId('stream-status')).toHaveText('卡住')
  be.send({ type: 'keypoints', kp: KP, timing: null })
  await expect(page.getByTestId('stream-status')).toHaveText('即時')

  // 結束這組：送 end_set；set_end → 這組 3 下、報告產生中；report_ready → 看報告連結
  await page.getByRole('button', { name: '結束這組' }).click()
  await expect.poll(() => be.texts.map((m) => JSON.parse(m) as { type: string }).filter((m) => m.type === 'end_set')).toEqual([{ type: 'end_set' }])
  be.send({ type: 'set_end', set: 1, count: 3, session_id: 'e2e-live-0001', reason: 'end_set', cues_suppressed: [] })
  const row = page.getByTestId('stream-set')
  await expect(row).toContainText('第 1 組：3 下')
  await expect(row).toContainText('你按了結束這組')
  await expect(row).toContainText('報告產生中…')
  await expect(page.getByTestId('stream-count')).toHaveText('0')
  be.send({ type: 'report_ready', set: 1, session_id: 'e2e-live-0001' })
  const link = page.getByRole('link', { name: '看報告 →' })
  await expect(link).toHaveAttribute('href', '/report/e2e-live-0001')

  // 390 寬：整個鏡頭畫面在框裡（contain）、框不超出畫面寬，按鈕在畫面下面、不疊在畫面上
  const stage = (await page.getByTestId('stream-stage').boundingBox())!
  expect(stage.x).toBeGreaterThanOrEqual(0)
  expect(stage.x + stage.width).toBeLessThanOrEqual(390)
  await expect(page.getByTestId('stream-stage').locator('video')).toHaveCSS('object-fit', 'contain')
  for (const name of ['結束這組', '停止']) {
    const btn = (await page.getByRole('button', { name }).boundingBox())!
    expect(btn.y, `「${name}」在畫面下面`).toBeGreaterThanOrEqual(stage.y + stage.height)
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.screenshot({ path: testInfo.outputPath('stream-390.png'), fullPage: true })

  // 停止：DELETE（不帶示範碼）→ 已結束、鏡頭關掉
  await page.getByRole('button', { name: '停止' }).click()
  await expect(page.getByTestId('stream-status')).toHaveText('已結束')
  expect(be.deletes).toEqual([{ path: `/api/live/sessions/${LIVE_ID}`, auth: null }])
  await expect(page.getByTestId('stream-closed')).toHaveText('你按了停止。')
  expect(await page.getByTestId('stream-stage').locator('video').evaluate((v: HTMLVideoElement) => v.srcObject)).toBeNull()
  await expect(page.getByRole('button', { name: '開始' })).toBeVisible()
  await expect(page.getByTestId('stream-page')).toHaveAttribute('data-invalid', '0')

  const seen = await statusLog()
  expect(seen).toEqual(expect.arrayContaining(['還沒開始', '連線中', '即時', '卡住', '已結束']))
  for (const s of seen) expect(s, '狀態文字只有中文').toMatch(/^\p{Script=Han}+$/u)
})

test('斷線：非正常關閉就重連（同一個 live_id），續接的 hello 帶目前的次數', async ({ page }) => {
  const be = await fakeBackend(page, { mode: 'live', apiBase: API, accessCode: CODE, lang: 'zh' })
  await page.goto('/stream/bicep_curl')
  const statusLog = await recordStatus(page)
  await page.getByRole('button', { name: '開始' }).click()
  await expect.poll(() => be.sockets.length).toBe(1)
  be.send(hello())
  for (const n of [1, 2]) be.send(rep(n))
  await expect(page.getByTestId('stream-count')).toHaveText('2')

  await be.sockets[0].close({ code: 1011, reason: 'server hiccup' })
  await expect(page.getByTestId('stream-status')).toHaveText('斷線')
  await expect.poll(() => be.sockets.length, { timeout: 10_000 }).toBe(2)
  be.send(hello({ resumed: true, set: 1, count: 2 }))
  await expect(page.getByTestId('stream-status')).toHaveText('即時')
  await expect(page.getByTestId('stream-count')).toHaveText('2')
  expect(be.posts, '續接不建新場次').toHaveLength(1)

  // 後端那邊結束（閒置）：已結束、不再重連
  be.send({ type: 'closed', reason: 'idle' })
  await be.sockets[1].close({ code: 1000, reason: 'idle' })
  await expect(page.getByTestId('stream-status')).toHaveText('已結束')
  await expect(page.getByTestId('stream-closed')).toHaveText('太久沒有畫面，自動結束。')
  await page.waitForTimeout(2000)
  expect(be.sockets).toHaveLength(2)
  expect(await statusLog()).toEqual(['還沒開始', '連線中', '即時', '斷線', '即時', '已結束'])
})

test.describe('1440×900', () => {
  test.use({ viewport: { width: 1440, height: 900 } })

  test('英文：從選動作進來；畫面上不露合約代碼（狀態、原因、錯誤都是句子）', async ({ page }, testInfo) => {
    const be = await fakeBackend(page, { mode: 'live', apiBase: API, accessCode: CODE, lang: 'en' })
    await page.goto('/stream')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Server streaming')
    await page.getByTestId('exercise-picker').locator('[data-exercise="bicep_curl"]').click()
    await expect(page).toHaveURL(/\/stream\/bicep_curl$/)

    await page.getByRole('button', { name: 'Start' }).click()
    await expect.poll(() => be.sockets.length).toBe(1)
    expect(be.posts[0].body.lang, '英文介面建場次帶 en').toBe('en')
    be.send(hello())
    await expect(page.getByTestId('stream-status')).toHaveText('Live')
    be.send({ type: 'keypoints', kp: KP, timing: null })
    for (const n of [1, 2]) be.send(rep(n))
    be.send({
      type: 'cue', set: 1, reps: [1, 2], severity: 'major', rule_id: 'trunk_swing', feature: 'trunk_swing_deg', op: '>', threshold: 10, value: 13.4, unit: 'deg',
      text: { en: 'Keep your body still; move only at the elbow', zh: '身體不要擺，只動手肘' }, rep: 2, n_in_set: 1, timing: null,
    })
    await expect(page.getByTestId('stream-cue')).toHaveText('Rep 2: Keep your body still; move only at the elbow')
    await expect.poll(() => inked(page)).toBeGreaterThan(200)
    await page.screenshot({ path: testInfo.outputPath('stream-1440-live.png'), fullPage: true })
    // 一組結束：提示清掉，換成這組的結果
    be.send({ type: 'set_end', set: 1, count: 2, session_id: 'e2e-live-0002', reason: 'idle', cues_suppressed: [] })
    be.send({ type: 'report_ready', set: 1, session_id: 'e2e-live-0002' })
    be.send({ type: 'set_discarded', set: 2, count: 0, reason: 'no_reps' })
    be.send({ type: 'error', code: 'bad_message', message: 'text must be ping or end_set' })
    be.send({ type: 'stats', received: 120, dropped: 4, fps: 9.8 })
    await expect(page.getByTestId('stream-cue')).toHaveCount(0)
    await expect(page.getByRole('link', { name: 'See report →' })).toHaveAttribute('href', '/report/e2e-live-0002')
    await expect(page.getByTestId('stream-set')).toHaveCount(2)
    await expect(page.getByTestId('stream-stats')).toContainText('Server got 120 · 9.8 per second · dropped 4')
    await page.screenshot({ path: testInfo.outputPath('stream-1440.png'), fullPage: true })

    be.send({ type: 'closed', reason: 'superseded' })
    await expect(page.getByTestId('stream-status')).toHaveText('Ended')
    const text = await page.locator('main').innerText()
    expect(text, '英文介面不露 snake_case').not.toMatch(/\b[a-z]+_[a-z_]+\b/)
    await expect(page.getByTestId('stream-page')).toHaveAttribute('data-invalid', '0')
  })
})

test('不是真後端模式：提示要接真後端；建場次失敗講原因、回到還沒開始', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', '"zh"'))
  // 範例資料模式打同源；這裡讓建場次回 401，看錯誤訊息（共用 mock 不動）
  await page.route('**/api/live/sessions', (route) => route.fulfill({ status: 401, json: { error: { code: 'unauthorized', message: 'missing demo code' } } }))
  await page.goto('/stream/bicep_curl')
  await expect(page.getByTestId('stream-need-live')).toContainText('伺服器串流要接真後端')
  await page.getByRole('button', { name: '開始' }).click()
  await expect(page.getByTestId('stream-problem')).toHaveText('後端不接受示範碼，請到設定頁確認。')
  await expect(page.getByTestId('stream-status')).toHaveText('還沒開始')
  expect(await page.getByTestId('stream-stage').locator('video').evaluate((v: HTMLVideoElement) => v.srcObject), '建場次失敗要關鏡頭').toBeNull()
})
