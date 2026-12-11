/// <reference lib="dom" />
// ↑ page.evaluate／addInitScript 裡的程式跑在瀏覽器：要 DOM 型別（tsconfig.node.json 只有 ES2023）。
import { expect, test, type Page } from '@playwright/test'

// WebSocket 傳 JPEG：Chromium 假相機 → 本機 dev server 的 Worker mock（worker/live-mock.ts，照 C1f：
// POST /api/live/sessions 拿 live_id → WS ?live_id=；每 10 張回一個 rep_counted 和一則 stats）。
test.use({
  permissions: ['camera'],
  launchOptions: { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] },
})

const FRAMES_PER_REP = 10 // 同 worker/live-mock.ts

/** 開頁前裝好：記下狀態列出現過的每個字（「重新連線中」可能只出現一下子）。 */
async function recordStates(page: Page) {
  await page.addInitScript(() => {
    const states: string[] = []
    ;(window as unknown as { __states: string[] }).__states = states
    new MutationObserver(() => {
      const text = document.querySelector('[data-testid="live-state"]')?.textContent
      if (text && states.at(-1) !== text) states.push(text)
    }).observe(document, { subtree: true, childList: true, characterData: true })
  })
}
const states = (page: Page) => page.evaluate(() => (window as unknown as { __states: string[] }).__states)

const num = async (page: Page, id: string) => Number(await page.getByTestId(id).textContent())

/** 設定頁：連線方式選 WebSocket，fps、長邊照給的值（沒給就確認是預設 10、480）。 */
async function configure(page: Page, opts: { fps?: number; longEdge?: number } = {}) {
  await page.goto('/settings')
  const section = page.getByRole('group', { name: 'Live mode' })
  await section.getByRole('radio', { name: 'WebSocket (JPEG frames)' }).check()
  const fps = section.getByLabel('Frames per second')
  const longEdge = section.getByLabel('Image size (long edge, px)')
  if (opts.fps) await fps.selectOption(String(opts.fps))
  else await expect(fps).toHaveValue('10')
  if (opts.longEdge) await longEdge.selectOption(String(opts.longEdge))
  else await expect(longEdge).toHaveValue('480')
}

test('假相機送 JPEG 到 Worker 的 mock：每 10 張回一下，畫面次數增加；stats 顯示實際送出的 fps', async ({ page }, testInfo) => {
  // 從瀏覽器這端數實際送出的二進位影格，並確認是 JPEG（FF D8 開頭）
  const sent = { frames: 0, notJpeg: 0, pings: 0 }
  const urls: string[] = []
  page.on('websocket', (ws) => {
    if (!ws.url().includes('/api/live/')) return // 不算 Vite dev server 自己的連線
    urls.push(ws.url())
    ws.on('framesent', ({ payload }) => {
      if (typeof payload === 'string') sent.pings += JSON.parse(payload).type === 'ping' ? 1 : 0
      else if (payload[0] === 0xff && payload[1] === 0xd8) sent.frames += 1
      else sent.notJpeg += 1
    })
  })
  await configure(page)
  await page.goto('/live?exercise=bicep_curl')
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByTestId('live-state')).toHaveText('Connected')

  const count = page.getByTestId('live-count')
  await expect.poll(async () => Number(await count.textContent()), { timeout: 15_000 }).toBeGreaterThanOrEqual(3)
  await page.getByText('Connection', { exact: true }).click()
  await expect.poll(() => num(page, 'stat-server')).toBeGreaterThan(0) // 後端的 stats 也到了

  const reps = Number(await count.textContent())
  const framesSent = await num(page, 'stat-sent')
  const fps = await num(page, 'stat-fps')
  const server = await num(page, 'stat-server')
  await page.screenshot({ path: testInfo.outputPath('live-ws.png'), fullPage: true })
  testInfo.annotations.push({
    type: 'stats',
    description: `reps=${reps} sent=${framesSent} fps=${fps} server=${server} size=${await page.getByTestId('stat-size').textContent()} dropped=${await num(page, 'stat-dropped')} wire=${JSON.stringify(sent)}`,
  })

  // 次數對得上送出的張數：後端每收 10 張回一下
  expect(reps).toBeLessThanOrEqual(Math.floor(framesSent / FRAMES_PER_REP))
  expect(reps).toBeGreaterThanOrEqual(Math.floor(server / FRAMES_PER_REP))
  // 實際送出的 fps 接近設定的每秒 10 張
  expect(fps).toBeGreaterThanOrEqual(6)
  expect(fps).toBeLessThanOrEqual(10.5)
  await expect(page.getByTestId('stat-size')).toHaveText('480×360') // 假相機 640×480，長邊縮到 480
  // 線上真的是 JPEG，張數跟畫面上的數字一致
  expect(sent.notJpeg).toBe(0)
  expect(sent.frames).toBeGreaterThanOrEqual(framesSent)
  expect(sent.pings).toBeGreaterThan(0) // 接上就送一次，之後每 10 秒
  // 先建立場次，再用 live_id 連線（瀏覽器的 WebSocket 帶不了標頭）
  expect(urls).toHaveLength(1)
  expect(urls[0]).toMatch(/\/api\/live\/ws\?live_id=[0-9a-f]{32}$/)
  const liveId = new URL(urls[0]!).searchParams.get('live_id')!

  // 停止：關連線並 DELETE 這一場
  const deleted = page.waitForResponse((r) => r.request().method() === 'DELETE' && r.url().endsWith(`/api/live/sessions/${liveId}`))
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByTestId('live-state')).toHaveText('Stopped')
  expect((await (await deleted).json()) as { state: string; closed_reason: string }).toMatchObject({ state: 'closed', closed_reason: 'stopped' })
})

test('設定改成每秒 5 張、長邊 320：實際送出跟著變', async ({ page }, testInfo) => {
  await configure(page, { fps: 5, longEdge: 320 })
  await page.getByRole('group', { name: 'Live mode' }).screenshot({ path: testInfo.outputPath('settings-live.png') })
  await page.goto('/live')
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByTestId('live-state')).toHaveText('Connected')
  await page.getByText('Connection', { exact: true }).click()
  await expect.poll(() => num(page, 'stat-sent'), { timeout: 10_000 }).toBeGreaterThanOrEqual(12)
  const fps = await num(page, 'stat-fps')
  expect(fps).toBeGreaterThanOrEqual(3)
  expect(fps).toBeLessThanOrEqual(5.5)
  await expect(page.getByTestId('stat-size')).toHaveText('320×240')
})

/**
 * 心跳：用 Playwright 轉接 WebSocket（前端 ↔ 真的 Worker mock），需要時把 mock 回的訊息全部攔掉，
 * 並用假時鐘一秒一秒推進 36 秒（每步之間讓訊息真的送達）。C1f：手機 30 秒什麼都沒收到才當斷線。
 */
async function heartbeatRun(page: Page, silenceFirstConnection: boolean) {
  let connections = 0
  let muted = false
  await page.routeWebSocket(/\/api\/live\/ws/, (ws) => {
    connections += 1
    const mine = connections
    const server = ws.connectToServer()
    server.onMessage((message) => {
      if (!(muted && mine === 1)) ws.send(message)
    })
  })
  await recordStates(page)
  await page.clock.install()
  await configure(page)
  await page.goto('/live')
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByTestId('live-state')).toHaveText('Connected')

  muted = silenceFirstConnection
  for (let s = 0; s < 36; s += 1) {
    await page.clock.runFor(1000)
    await page.waitForTimeout(50)
  }
  await expect(page.getByTestId('live-state')).toHaveText('Connected')
  await page.getByText('Connection', { exact: true }).click()
  return { connections, states: await states(page), reconnects: await num(page, 'stat-reconnects') }
}

test('mock 30 秒不回心跳：前端判定斷線、進重連，重連後回到已連線', async ({ page }, testInfo) => {
  const run = await heartbeatRun(page, true)
  testInfo.annotations.push({ type: 'heartbeat', description: JSON.stringify(run) })
  expect(run.states).toEqual(['Ready', 'Connecting…', 'Connected', 'Reconnecting…', 'Connected'])
  expect(run.connections).toBe(2)
  expect(run.reconnects).toBe(1)
})

test('心跳正常時 36 秒都不重連', async ({ page }, testInfo) => {
  const run = await heartbeatRun(page, false)
  testInfo.annotations.push({ type: 'heartbeat', description: JSON.stringify(run) })
  expect(run.states).toEqual(['Ready', 'Connecting…', 'Connected'])
  expect(run.connections).toBe(1)
  expect(run.reconnects).toBe(0)
})
