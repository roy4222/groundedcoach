import { existsSync } from 'node:fs'
import path from 'node:path'
import { expect, test, type Page } from '@playwright/test'

/**
 * dev server 熱更新的錯誤不算這頁的錯：別的 spec 會暫時寫入 src/ 底下的檔（例如 3D 預覽位的假元件），
 * vite 重新載入（網址帶 ?t=）或 /@vite/client 報的錯只在 dev 出現，正式 build 不會有。
 */
const fromHotReload = (url: string) => url.includes('/@vite/client') || /[?&]t=\d+/.test(url)

// 頁面內錄一組（mock）：Chromium 的假相機（測試圖樣），攔截 getUserMedia 記下每次要的設定。
// 只證明桌機 Chromium 的流程；真手機的格式、方向看 X17 與 D8b1。

test.use({
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
  permissions: ['camera'],
})

const CAPTURE = '/capture?exercise=bicep_curl'
const UPLOAD = /\/upload\?exercise=bicep_curl$/
/** D8a5 的 clipStore 合併後才有；有就檢查錄好的片有交棒過去。 */
const HAS_CLIP_STORE = existsSync(path.join(import.meta.dirname, '../src/lib/clipStore.ts'))

type Options = { denyCamera?: boolean; denyWakeLock?: boolean }

/** 開頁前裝好：攔截 getUserMedia（記下設定、可模擬拒絕）、可模擬 Wake Lock 被拒。 */
async function prepare(page: Page, options: Options = {}) {
  await page.addInitScript((o: Options) => {
    const w = globalThis as unknown as Record<string, any>
    w.__gum = []
    w.__wakeLockRequests = 0
    const media = w.navigator.mediaDevices
    const original = media.getUserMedia.bind(media)
    media.getUserMedia = (constraints: unknown) => {
      w.__gum.push(JSON.parse(JSON.stringify(constraints)))
      if (o.denyCamera) return Promise.reject(new w.DOMException('Permission denied', 'NotAllowedError'))
      return original(constraints)
    }
    if (o.denyWakeLock)
      Object.defineProperty(w.navigator, 'wakeLock', {
        configurable: true,
        value: {
          request: () => {
            w.__wakeLockRequests += 1
            return Promise.reject(new w.DOMException('Wake Lock permission request denied', 'NotAllowedError'))
          },
        },
      })
  }, options)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && !fromHotReload(m.location().url) && errors.push(m.text()))
  const urls: string[] = []
  page.on('framenavigated', (f) => f === page.mainFrame() && urls.push(f.url()))
  return { errors, urls }
}

/** 數 set_end：直接訂閱 app 用的同一個事件模組（dev server 上同一個網址就是同一個模組）。 */
async function countSetEnd(page: Page) {
  await page.evaluate(async () => {
    const w = globalThis as unknown as Record<string, any>
    const url = '/src/lib/events.ts'
    const events = await import(/* @vite-ignore */ url)
    w.__setEnds = []
    events.on('set_end', (payload: unknown) => w.__setEnds.push(payload))
  })
  return () => page.evaluate(() => (globalThis as unknown as Record<string, any>).__setEnds as unknown[])
}

const gumCalls = (page: Page) =>
  page.evaluate(() => (globalThis as unknown as Record<string, any>).__gum as { audio: unknown; video: unknown }[])

async function takeInfo(page: Page) {
  const src = await page.getByTestId('take-preview').getAttribute('src')
  return page.evaluate(async (url) => {
    const blob = await (await fetch(url!)).blob()
    return { size: blob.size, type: blob.type }
  }, src)
}

async function openCamera(page: Page) {
  await page.goto(CAPTURE)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Record a set')
  await expect(page.getByTestId('limit')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Record' })).toBeEnabled()
}

test('開相機 → 倒數 → 錄 3 秒 → 停 → 預覽 → 送出 → 進上傳流程；不收音；set_end 只發一次', async ({ page }, testInfo) => {
  const { errors, urls } = await prepare(page)
  await openCamera(page)
  const setEnds = await countSetEnd(page)
  // 右上角是預覽位元件（demo 模式），只有一個
  await expect(page.getByTestId('capture-demo').getByTestId('preview-slot')).toHaveAttribute('data-mode', 'demo')
  await expect(page.getByTestId('preview-slot')).toHaveCount(1)

  // 不收音守門：每一次開相機都要 audio: false，而且是後鏡頭 1280×720
  const calls = await gumCalls(page)
  expect(calls.length).toBeGreaterThan(0)
  for (const c of calls) expect(c.audio).toBe(false)
  expect(calls.at(-1)!.video).toEqual({ facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } })

  await page.getByRole('button', { name: 'Record' }).click()
  await expect(page.getByTestId('countdown')).toHaveText('3')
  await expect(page.getByTestId('recording')).toBeVisible({ timeout: 5000 })
  await page.waitForTimeout(3000)
  await page.screenshot({ path: testInfo.outputPath('capture-recording.png') })
  // 連按兩下停止（同一個瀏覽器工作內，畫面還沒換掉）：一組結束仍只算一次
  await page.getByRole('button', { name: 'Stop' }).evaluate((b) => {
    const button = b as unknown as { click: () => void }
    button.click()
    button.click()
  })

  await expect(page.getByTestId('take-preview')).toBeVisible()
  const take = await takeInfo(page)
  expect(take.size).toBeGreaterThan(10_000)
  expect(take.type).toMatch(/^video\/(mp4|webm)/)
  await page.waitForTimeout(1000)
  expect(await setEnds()).toEqual([{ exercise: 'bicep_curl', reps: 0 }])
  await page.screenshot({ path: testInfo.outputPath('capture-preview.png') })

  await page.getByRole('button', { name: 'Analyze this set' }).click()
  await expect.poll(() => urls.some((u) => UPLOAD.test(u))).toBe(true)
  if (HAS_CLIP_STORE) {
    const handed = await page.evaluate(async () => {
      const url = '/src/lib/clipStore.ts'
      const store = await import(/* @vite-ignore */ url)
      return Boolean(store.getPendingClip?.())
    })
    expect(handed).toBe(true)
  }
  expect(errors).toEqual([])
})

test('錄到上限自動停（上限調成 2 秒）', async ({ page }) => {
  const { errors } = await prepare(page)
  await page.route('**/api/limits', (route) =>
    route.fulfill({
      json: { max_bytes: 95_000_000, max_duration_sec: 2, accepted_types: ['video/mp4', 'video/webm'] },
    }),
  )
  await openCamera(page)
  await expect(page.getByTestId('limit')).toHaveAttribute('data-sec', '2')
  const setEnds = await countSetEnd(page)

  await page.getByRole('button', { name: 'Record' }).click()
  await expect(page.getByTestId('recording')).toBeVisible({ timeout: 5000 })
  const started = Date.now()
  // 不按停止
  await expect(page.getByTestId('take-preview')).toBeVisible({ timeout: 6000 })
  const elapsed = Date.now() - started
  // 錄滿的總長＝上限減餘裕（recorder.ts 的 MARGIN_MS，0.5 秒）＝約 1.5 秒，再加上畫面反應的時間
  expect(elapsed).toBeGreaterThan(1000)
  expect(elapsed).toBeLessThan(4500)
  expect((await takeInfo(page)).size).toBeGreaterThan(0)
  expect(await setEnds()).toHaveLength(1)
  expect(errors).toEqual([])
})

test('相機權限被拒：顯示說明與「改用選片上傳」', async ({ page }, testInfo) => {
  const { errors } = await prepare(page, { denyCamera: true })
  await page.goto(CAPTURE)
  const alert = page.getByRole('alert')
  await expect(alert).toContainText('Camera access is blocked')
  const upload = alert.getByRole('link', { name: 'Upload a video instead' })
  await expect(upload).toHaveAttribute('href', '/upload?exercise=bicep_curl')
  await expect(page.getByRole('button', { name: 'Record' })).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('capture-denied.png') })
  expect(errors).toEqual([])
})

test('沒帶動作：不開相機，請使用者先選動作', async ({ page }) => {
  const { errors } = await prepare(page)
  for (const url of ['/capture', '/capture?exercise=']) {
    await page.goto(url)
    await expect(page.getByText('Pick an exercise first.')).toBeVisible()
    await page.waitForTimeout(500)
    expect(await gumCalls(page)).toEqual([])
  }
  expect(errors).toEqual([])
})

test('相機被系統收回（切 App、被別的 App 搶走）：顯示原因，按再試一次重開', async ({ page }) => {
  const { errors } = await prepare(page)
  await openCamera(page)
  await page.getByTestId('camera-live').evaluate((v) => {
    const w = globalThis as unknown as Record<string, any>
    for (const track of (v as unknown as { srcObject: any }).srcObject.getVideoTracks())
      track.dispatchEvent(new w.Event('ended'))
  })
  const alert = page.getByRole('alert')
  await expect(alert).toContainText('Another app is using the camera')
  await alert.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByRole('button', { name: 'Record' })).toBeEnabled()
  expect((await gumCalls(page)).length).toBeGreaterThanOrEqual(2)
  expect(errors).toEqual([])
})

test('Wake Lock 被拒不報錯：照樣錄完', async ({ page }) => {
  const { errors } = await prepare(page, { denyWakeLock: true })
  await openCamera(page)
  await page.getByRole('button', { name: 'Record' }).click()
  await expect(page.getByTestId('recording')).toBeVisible({ timeout: 5000 })
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByTestId('take-preview')).toBeVisible()
  expect(await page.evaluate(() => (globalThis as unknown as Record<string, any>).__wakeLockRequests)).toBeGreaterThan(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(errors).toEqual([])
})
