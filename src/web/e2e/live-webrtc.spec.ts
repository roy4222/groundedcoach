import { expect, test, type Page } from '@playwright/test'
import {
  BACKEND,
  backendSession,
  blockOffer,
  fakeCameraArgs,
  note,
  num,
  recorded,
  SKIP_REASON,
  startSet,
  statsText,
  stopIfRunning,
  setupLiveBackend,
} from './live-backend.ts'

/**
 * D8d4 步驟 1：Chromium 假相機經 WebRTC 連真的收流端（C 區塊 D7b2），事件走資料通道 gc-events 回來。
 *   GC_E2E_BACKEND_URL=<後端> npm --prefix src/web run e2e -- e2e/live-webrtc.spec.ts
 * 後端要有計次引擎（D14a）才看得到次數；沒有姿勢模型的機器用假姿勢（GC_POSE_BACKEND=fake）。
 * 這支只驗「連得上、影格到後端、事件從資料通道回來、連不上會退回」；次數對不對看 live.live.spec.ts。
 * 後端同時只有一場（新的一場會把舊的關掉）：設了 GC_E2E_BACKEND_URL 時 playwright 一次只跑一支。
 */
test.skip(!BACKEND, SKIP_REASON)
test.use({ permissions: ['camera'], launchOptions: { args: fakeCameraArgs() } })
test.setTimeout(90_000)

const FALLBACK_LIMIT_MS = 5_000

/** 記下瀏覽器開過的即時 WebSocket（`/api/live/ws`；dev server 的熱更新連線不算）。 */
function watchSockets(page: Page) {
  const sockets: { url: string; frames: number }[] = []
  page.on('websocket', (ws) => {
    if (!new URL(ws.url()).pathname.endsWith('/api/live/ws')) return
    const s = { url: ws.url(), frames: 0 }
    sockets.push(s)
    ws.on('framesent', ({ payload }) => {
      if (typeof payload !== 'string' && payload[0] === 0xff && payload[1] === 0xd8) s.frames += 1
    })
  })
  return sockets
}

test('WebRTC 連上真後端：connected、後端收到影格、事件從 gc-events 回來、畫面次數更新；位址正確時一直留在 WebRTC', async ({ page }, testInfo) => {
  const sockets = watchSockets(page)
  await setupLiveBackend(page, 'auto')
  await page.goto('/live?exercise=bicep_curl')
  const liveId = await startSet(page)

  await expect(page.getByTestId('live-state')).toHaveText('Connected', { timeout: 15_000 })
  await expect(page.getByTestId('live-transport')).toHaveAttribute('data-transport', 'webrtc')
  await expect.poll(async () => (await recorded(page)).pcStates.flat(), { timeout: 10_000 }).toContain('connected')

  // 後端回報收到影格（直接問後端）
  await expect.poll(async () => (await backendSession(page, liveId)).frames_received ?? 0, { timeout: 15_000 }).toBeGreaterThan(0)

  // 畫面次數（或後端統計）有更新，事件是從資料通道進來的
  await expect
    .poll(async () => (await num(page, 'live-count')) > 0 || (await num(page, 'stat-server').catch(() => 0)) > 0, { timeout: 30_000 })
    .toBe(true)

  // 留在 WebRTC：再看 6 秒，沒換成 WebSocket
  await page.waitForTimeout(6_000)
  await expect(page.getByTestId('live-transport')).toHaveAttribute('data-transport', 'webrtc')
  const stats = await statsText(page)
  const rec = await recorded(page)
  const backend = await backendSession(page, liveId)
  await page.screenshot({ path: testInfo.outputPath('live-webrtc.png'), fullPage: true })
  const events = rec.dcTypes.reduce<Record<string, number>>((m, t) => ({ ...m, [t]: (m[t] ?? 0) + 1 }), {})
  note(testInfo, 'browser', `pc=${JSON.stringify(rec.pcStates)} dc=${JSON.stringify(rec.dcLabels)} events=${JSON.stringify(events)} counts=${JSON.stringify(rec.counts)} states=${JSON.stringify(rec.states)}`)
  note(testInfo, 'stats', stats)
  note(testInfo, 'backend', JSON.stringify(backend))

  expect(sockets).toEqual([]) // 沒開 WebSocket：事件只可能從資料通道來
  expect(rec.dcLabels).toEqual(['gc-events'])
  expect(rec.dcTypes[0]).toBe('hello')
  expect(rec.dcTypes.filter((t) => t === 'rep_counted' || t === 'stats').length).toBeGreaterThan(0)
  expect(backend.transport).toBe('webrtc')
  expect(await num(page, 'stat-sent')).toBeGreaterThan(0)
  await expect(page.getByTestId('stat-path')).toHaveText('Direct')
  expect(rec.states).not.toContain('Reconnecting…')

  // 停止（或這一組已經自己結束）：後端那一場關掉（DELETE）
  await stopIfRunning(page)
  await expect(page.getByTestId('live-state')).toHaveText(/^(Stopped|Set finished)$/)
  await expect.poll(async () => (await backendSession(page, liveId)).state).toBe('closed')
})

test('offer 端點指到不存在的位址：5 秒內退回 WebSocket（同一個 live_id），畫面標示 WebSocket，影格照樣到後端', async ({ page }, testInfo) => {
  const sockets = watchSockets(page)
  await setupLiveBackend(page, 'auto')
  await blockOffer(page)
  await page.goto('/live?exercise=bicep_curl')
  const t0 = Date.now()
  const liveId = await startSet(page)

  await expect(page.getByTestId('live-transport')).toHaveAttribute('data-transport', 'ws_jpeg', { timeout: FALLBACK_LIMIT_MS })
  const switchedMs = Date.now() - t0
  await expect(page.getByTestId('live-state')).toHaveText('Connected', { timeout: 10_000 })
  await expect.poll(() => sockets[0]?.frames ?? 0, { timeout: 10_000 }).toBeGreaterThan(5)
  await expect.poll(async () => (await backendSession(page, liveId)).frames_received ?? 0).toBeGreaterThan(0)
  const rec = await recorded(page)
  note(testInfo, 'fallback', `switched_ms=${switchedMs} ws=${JSON.stringify(sockets)} states=${JSON.stringify(rec.states)}`)
  note(testInfo, 'stats', await statsText(page))
  note(testInfo, 'backend', JSON.stringify(await backendSession(page, liveId)))
  await page.screenshot({ path: testInfo.outputPath('live-fallback.png'), fullPage: true })

  expect(switchedMs).toBeLessThan(FALLBACK_LIMIT_MS)
  expect(sockets).toHaveLength(1)
  expect(new URL(sockets[0]!.url).searchParams.get('live_id')).toBe(liveId)
  expect(rec.states).not.toContain('Reconnecting…') // 退回不算斷線
  await stopIfRunning(page)
})

test('offer 送到了但 ICE 打不通（雙方的候選位址都改成到不了的 IP）：5 秒一到就退回 WebSocket', async ({ page }, testInfo) => {
  const sockets = watchSockets(page)
  await setupLiveBackend(page, 'auto')
  // 送給後端的 offer、回給瀏覽器的 answer，候選位址都改成 TEST-NET（192.0.2.1，到不了）
  const unreachable = (sdp: string) =>
    sdp.replace(/^(a=candidate:\S+ \d+ \S+ \d+ )\S+( \d+ typ)/gm, '$1192.0.2.1$2').replace(/^c=IN IP4 .*$/gm, 'c=IN IP4 192.0.2.1')
  await page.route(`${BACKEND}/api/live/rtc/offer`, async (route) => {
    const body = route.request().postDataJSON() as { sdp: string }
    const response = await route.fetch({ postData: JSON.stringify({ ...body, sdp: unreachable(body.sdp) }) })
    const answer = (await response.json()) as { sdp: string }
    await route.fulfill({
      status: response.status(),
      headers: { 'content-type': 'application/json', 'access-control-allow-origin': '*' },
      body: JSON.stringify({ ...answer, sdp: unreachable(answer.sdp) }),
    })
  })
  await page.goto('/live?exercise=bicep_curl')
  const t0 = Date.now()
  const liveId = await startSet(page)

  await expect(page.getByTestId('live-transport')).toHaveAttribute('data-transport', 'webrtc')
  await expect(page.getByTestId('live-transport')).toHaveAttribute('data-transport', 'ws_jpeg', { timeout: FALLBACK_LIMIT_MS + 3_000 })
  const switchedMs = Date.now() - t0
  await expect(page.getByTestId('live-state')).toHaveText('Connected', { timeout: 10_000 })
  await expect.poll(async () => (await backendSession(page, liveId)).frames_received ?? 0, { timeout: 10_000 }).toBeGreaterThan(0)
  const rec = await recorded(page)
  note(testInfo, 'fallback', `switched_ms=${switchedMs} pc=${JSON.stringify(rec.pcStates)} ws_frames=${JSON.stringify(sockets.map((s) => s.frames))}`)

  expect(rec.pcStates.flat()).not.toContain('connected') // WebRTC 真的沒打通
  expect(switchedMs).toBeGreaterThanOrEqual(FALLBACK_LIMIT_MS) // 是 5 秒的計時退回的
  expect(switchedMs).toBeLessThan(FALLBACK_LIMIT_MS + 2_000)
  expect(new URL(sockets[0]!.url).searchParams.get('live_id')).toBe(liveId)
  await stopIfRunning(page)
})
