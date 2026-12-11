import { expect, test, type Page } from '@playwright/test'
import {
  BACKEND,
  blockOffer,
  expectedCues,
  fakeCameraArgs,
  note,
  num,
  recorded,
  SKIP_REASON,
  startSet,
  statsText,
  setupLiveBackend,
} from './live-backend.ts'

/**
 * D8d4 步驟 2：整條接通。假相機 → 兩種傳輸 → 真的收流端＋計次引擎 → 畫面次數、一組結束能開分析畫面。
 *   GC_E2E_BACKEND_URL=<後端> npm --prefix src/web run e2e -- e2e/live.live.spec.ts
 * - GC_E2E_FAKE_VIDEO：假相機餵的影片（.y4m／.mjpeg）。驗收用 fixed_clip（固定彎舉片，6 下；只放本機、不進 repo，
 *   前後要補靜止畫面，做法見 ROY-624 票）；沒給就是 Chromium 的測試圖（後端要用假姿勢才數得到）。
 * - GC_E2E_EXPECT_REPS：預期次數，預設 6。
 * - GC_E2E_EXPECT_CUES：預期的提示 rule_id（逗號分隔、照順序；空字串＝不該有提示）。沒設就只比
 *   「後端送的提示」和「畫面顯示的提示」一致，並把提示記進證據。
 * - GC_E2E_BACKEND_PID：後端程序的 PID（要在同一台機器）；有給才跑「後端停 5 秒再開」。
 *   驗收 2.2 的「關掉後端 5 秒」解讀成「後端暫停 5 秒」（本機用 SIGSTOP），PM 12/11 同意（ROY-624 留言）。
 * WebSocket 那一輪用「自動」並擋掉 offer：退回的 ws_jpeg 帶 C1f 的 live_id。
 * 後端同時只有一場（新的一場會把舊的關掉）：設了 GC_E2E_BACKEND_URL 時 playwright 一次只跑一支。
 */
test.skip(!BACKEND, SKIP_REASON)
test.use({ permissions: ['camera'], launchOptions: { args: fakeCameraArgs() } })
test.setTimeout(180_000)

const EXPECT = Number(process.env.GC_E2E_EXPECT_REPS ?? 6)
const CUES = expectedCues()
const tally = (types: string[]) => types.reduce<Record<string, number>>((n, t) => ({ ...n, [t]: (n[t] ?? 0) + 1 }), {})
const SET_LIMIT_MS = 150_000
const PAUSE_MS = 5_000
const RECOVER_LIMIT_MS = 10_000

const RUNS = [
  { name: 'WebRTC', setting: 'webrtc', blockRtc: false, via: 'webrtc' },
  { name: 'WebSocket', setting: 'auto', blockRtc: true, via: 'ws_jpeg' },
] as const

async function openLive(page: Page, run: (typeof RUNS)[number]) {
  await setupLiveBackend(page, run.setting)
  if (run.blockRtc) await blockOffer(page)
  await page.goto('/live?exercise=bicep_curl')
}

for (const run of RUNS) {
  test(`${run.name}：做完一組畫面次數剛好 ${EXPECT}，一組結束後能開分析畫面，全程不出現重連`, async ({ page }, testInfo) => {
    await openLive(page, run)
    const liveId = await startSet(page)
    await expect(page.getByTestId('live-transport')).toHaveAttribute('data-transport', run.via, { timeout: 10_000 })
    await expect(page.getByTestId('live-state')).toHaveText('Set finished', { timeout: SET_LIMIT_MS })
    const count = await num(page, 'live-count')
    const rec = await recorded(page)
    note(testInfo, 'run', `live_id=${liveId} via=${run.via} count=${count} counts=${JSON.stringify(rec.counts)} states=${JSON.stringify(rec.states)}`)
    note(testInfo, 'events', `dc=${JSON.stringify(tally(rec.dcTypes))} ws=${JSON.stringify(tally(rec.wsTypes))}`)
    note(testInfo, 'cues', `wire=${JSON.stringify(rec.wireCues)} screen=${JSON.stringify(rec.screenCues)} expect=${JSON.stringify(CUES)}`)
    note(testInfo, 'stats', await statsText(page))
    await page.screenshot({ path: testInfo.outputPath(`live-${run.via}.png`), fullPage: true })

    expect(count).toBe(EXPECT)
    expect(rec.counts).toEqual(Array.from({ length: EXPECT + 1 }, (_, i) => i)) // 一下一下加上去，沒有跳號或倒退
    expect(rec.states).toEqual(['Ready', 'Connecting…', 'Connected', 'Set finished'])
    await expect(page.getByTestId('live-transport')).toHaveAttribute('data-transport', run.via)
    // 提示：後端送來的每一則都上了畫面（一組最多 3 則，後端也守）；有給預期清單就要一字不差
    expect(rec.screenCues, '畫面顯示的提示和後端送的不一樣').toEqual(rec.wireCues)
    if (CUES) expect(rec.wireCues, '提示和 GC_E2E_EXPECT_CUES 不一樣').toEqual(CUES)

    // 分析畫面的連結帶這一組的 session_id（set_end 給的）；點下去會導到分析畫面的路徑。
    // 畫面本身是 D8a8：還沒合併時這條路徑會被導回首頁，所以先等「到過這個網址」再點。
    const report = page.getByRole('link', { name: 'See the report' })
    await expect(report).toBeVisible()
    const href = (await report.getAttribute('href')) ?? ''
    note(testInfo, 'report', href)
    expect(href).toMatch(/^\/report\/[^/?#]+$/)
    const opened = page.waitForURL((url) => url.pathname === href)
    await report.click()
    await opened
  })
}

test('跑到一半後端停 5 秒再開：畫面顯示重連中，10 秒內恢復，次數延續', async ({ page }, testInfo) => {
  const pid = Number(process.env.GC_E2E_BACKEND_PID)
  test.skip(!pid, '沒設 GC_E2E_BACKEND_PID（後端要在同一台機器）')
  await openLive(page, RUNS[0])
  await startSet(page)
  await expect(page.getByTestId('live-state')).toHaveText('Connected', { timeout: 15_000 })
  await expect.poll(() => num(page, 'live-count'), { timeout: 60_000 }).toBeGreaterThanOrEqual(2)
  const before = await num(page, 'live-count')

  // 「關掉後端」＝整個程序暫停（SIGSTOP）：不收影像、不回任何訊息，記憶體裡的場次還在。
  // 這是驗收 2.2 的解讀（不是殺掉重開：重開後場次不在，就變成開新的一場），PM 12/11 同意。
  const pausedAt = Date.now()
  process.kill(pid, 'SIGSTOP')
  let reconnectingMs: number | null = null
  try {
    // 後端停住的這 5 秒內，畫面就要顯示重連中
    reconnectingMs = await page
      .getByTestId('live-state')
      .filter({ hasText: 'Reconnecting…' })
      .waitFor({ timeout: PAUSE_MS })
      .then(() => Date.now() - pausedAt, () => null)
    await page.waitForTimeout(Math.max(0, PAUSE_MS - (Date.now() - pausedAt)))
  } finally {
    process.kill(pid, 'SIGCONT')
  }
  const resumedAt = Date.now()
  expect(reconnectingMs, '後端停住的 5 秒內沒有顯示重連中').not.toBeNull()
  await expect(page.getByTestId('live-state')).toHaveText('Connected', { timeout: RECOVER_LIMIT_MS })
  const recoverMs = Date.now() - resumedAt
  await expect(page.getByTestId('live-state')).toHaveText('Set finished', { timeout: SET_LIMIT_MS })
  const rec = await recorded(page)
  note(
    testInfo,
    'reconnect',
    `before=${before} paused_ms=${resumedAt - pausedAt} reconnecting_after_ms=${reconnectingMs} recover_ms=${recoverMs} counts=${JSON.stringify(rec.counts)} states=${JSON.stringify(rec.states)} pc=${JSON.stringify(rec.pcStates)}`,
  )
  note(testInfo, 'stats', await statsText(page))

  expect(rec.states).toContain('Reconnecting…')
  expect(recoverMs).toBeLessThan(RECOVER_LIMIT_MS)
  // 次數延續：一路只加不減，沒有從 0 或 1 重來
  expect(rec.counts.every((c, i) => i === 0 || c === rec.counts[i - 1]! + 1)).toBe(true)
  expect(rec.counts.at(-1)!).toBeGreaterThan(before)
})
