import { writeFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'

// X17 檢查頁（/probe）：Chromium 假相機跑一次「選片＋全部執行」，結果 JSON 每一項都要有結果或 unsupported。
// 這是瀏覽器模擬，不是真手機；真手機的結果由組員填 experiments/X17_device_probe/RESULT.md。
// 結果 JSON 與截圖存在 test-results/ 底下。
test.use({
  permissions: ['camera'],
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
})

/**
 * 「相簿裡的影片」：在頁面裡用 canvas 錄 1 秒 webm（repo 不放影片檔）。
 * 寫成字串，因為 e2e 的 tsconfig 沒有 DOM 型別（tsconfig.node.json 是共用檔，不為這張票改）。
 */
const MAKE_CLIP = `(async () => {
  const canvas = Object.assign(document.createElement('canvas'), { width: 320, height: 240 })
  const ctx = canvas.getContext('2d')
  const rec = new MediaRecorder(canvas.captureStream(30), { mimeType: 'video/webm' })
  const chunks = []
  rec.ondataavailable = (e) => chunks.push(e.data)
  const stopped = new Promise((r) => (rec.onstop = r))
  let frame = 0
  const timer = setInterval(() => {
    ctx.fillStyle = frame++ % 2 ? '#c33' : '#33c'
    ctx.fillRect(0, 0, 320, 240)
  }, 33)
  rec.start()
  await new Promise((r) => setTimeout(r, 1000))
  rec.stop()
  await stopped
  clearInterval(timer)
  const bytes = new Uint8Array(await new Blob(chunks).arrayBuffer())
  // 分段轉字串：一次展開整個檔案，檔案大時會超過函式參數上限
  let text = ''
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(text)
})()`

async function makeClip(page: Page): Promise<Buffer> {
  return Buffer.from((await page.evaluate(MAKE_CLIP)) as string, 'base64')
}

test('檢查頁：選片＋全部執行，JSON 每一項都有結果或 unsupported', async ({ page }, testInfo) => {
  test.setTimeout(90_000)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))

  await page.goto('/probe')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Device check')
  const probe = page.getByTestId('probe')
  await expect(probe).toHaveAttribute('data-phase', 'idle')
  await expect(page.locator('[data-check] [data-status]')).toHaveCount(0)

  await page.getByTestId('probe-pick').setInputFiles({ name: 'clip.webm', mimeType: 'video/webm', buffer: await makeClip(page) })
  await expect(page.locator('[data-check="pick"] [data-status]')).toBeVisible()

  await page.getByRole('textbox').fill('Playwright Chromium, fake camera (browser emulation, not a real phone)')
  await page.getByRole('button', { name: 'Run all' }).click()
  await expect(probe).toHaveAttribute('data-phase', 'running')
  await expect(probe).toHaveAttribute('data-phase', 'done', { timeout: 60_000 })

  const json = (await page.getByTestId('probe-json').textContent()) ?? ''
  writeFileSync(testInfo.outputPath('probe.json'), json)
  await page.screenshot({ path: testInfo.outputPath('probe-390.png'), fullPage: true })
  const report = JSON.parse(json)

  // 每一項都有結果或 unsupported：沒有還沒跑的、沒有檢查本身失敗的
  const statuses = Object.fromEntries(Object.entries(report.checks).map(([id, r]) => [id, (r as { status: string }).status]))
  expect(Object.keys(statuses).sort()).toEqual(
    ['audioVsCamera', 'peerConnection', 'pick', 'recorderFormats', 'recording', 'speechVsCamera', 'videoFrameCallback', 'wakeLock'],
  )
  for (const [id, status] of Object.entries(statuses)) expect(['ok', 'unsupported'], `${id}: ${JSON.stringify(report.checks[id])}`).toContain(status)
  // 畫面上每一項都有燈號（顏色＋圖示＋文字）
  await expect(page.locator('[data-check] [data-status]')).toHaveCount(8)

  // 環境與標籤有寫進去（人貼回來時分得出是哪支、哪個設定）
  expect(report.label).toContain('Playwright Chromium')
  expect(report.env.userAgent).toContain('Chrome')
  expect(report.env.secureContext).toBe(true)

  // Chromium 假相機下這幾項一定跑得出數字：錄影真的有產出、讀得出長寬；選片讀得出格式與長寬
  const { recording, pick, recorderFormats, videoFrameCallback, audioVsCamera } = report.checks
  expect(recorderFormats.supported).toContain('video/webm')
  expect(recording.bytes).toBeGreaterThan(1000)
  expect(recording.blobType).toMatch(/^video\//)
  expect(recording.decodable).toBe(true)
  expect(recording.width).toBeGreaterThan(0)
  expect(['portrait', 'landscape', 'square']).toContain(recording.orientation)
  expect(pick).toMatchObject({ type: 'video/webm', extension: 'webm', decodable: true, width: 320, height: 240 })
  expect(videoFrameCallback.callbacksIn2s).toBeGreaterThan(0)
  expect(audioVsCamera.framesBefore1s).toBeGreaterThan(0)
  expect(typeof audioVsCamera.cameraKeptRunning).toBe('boolean')
  expect(errors).toEqual([])
})
