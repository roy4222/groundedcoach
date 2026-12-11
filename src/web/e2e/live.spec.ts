/// <reference lib="dom" />
// ↑ page.evaluate／addInitScript 裡的程式跑在瀏覽器：要 DOM 型別（tsconfig.node.json 只有 ES2023）。
import { expect, test, type Page } from '@playwright/test'

// 即時頁骨架：Chromium 假相機＋假傳輸（mock 模式自動用 fixture，照 t 重播 C1f 的範例時間軸，不連網路）。
test.use({
  permissions: ['camera'],
  launchOptions: { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] },
})

type Recorded = { gum: MediaStreamConstraints[]; states: string[] }

/** 開頁前裝好：攔截 getUserMedia 記下條件；記下狀態列出現過的每個字（「連線中」只出現一下子）。 */
async function record(page: Page, opts: { denyCamera?: boolean } = {}) {
  await page.addInitScript((deny) => {
    const rec = { gum: [] as MediaStreamConstraints[], states: [] as string[] }
    ;(window as unknown as { __live: typeof rec }).__live = rec
    const md = navigator.mediaDevices
    const original = md.getUserMedia.bind(md)
    md.getUserMedia = (constraints?: MediaStreamConstraints) => {
      rec.gum.push(JSON.parse(JSON.stringify(constraints ?? {})))
      if (deny) return Promise.reject(new DOMException('denied', 'NotAllowedError'))
      return original(constraints)
    }
    new MutationObserver(() => {
      const text = document.querySelector('[data-testid="live-state"]')?.textContent
      if (text && rec.states.at(-1) !== text) rec.states.push(text)
    }).observe(document, { subtree: true, childList: true, characterData: true })
  }, opts.denyCamera ?? false)
}

const recorded = (page: Page) => page.evaluate(() => (window as unknown as { __live: Recorded }).__live)

test('開相機（不收音）→ 連線中 → 已連線 → 收到 set_end 顯示結束', async ({ page }, testInfo) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await record(page)

  await page.goto('/live?exercise=bicep_curl&fixture=bicep_curl_10reps&speed=4')
  const state = page.getByTestId('live-state')
  await expect(state).toHaveText('Ready')
  await page.getByRole('button', { name: 'Start' }).click()

  // 相機真的開了：<video> 拿到假相機的影像
  const video = page.getByTestId('live-video')
  await expect
    .poll(() => video.evaluate((v: HTMLVideoElement) => (v.srcObject as MediaStream | null)?.getVideoTracks()[0]?.readyState))
    .toBe('live')
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.videoWidth)).toBeGreaterThan(0)

  await expect(state).toHaveText('Connected')
  await expect(state).toHaveAttribute('data-state', 'live')
  await page.screenshot({ path: testInfo.outputPath('live-connected.png') })

  await expect(state).toHaveText('Set finished', { timeout: 15_000 })
  await expect(state).toHaveAttribute('data-state', 'ended')
  await expect(page.getByRole('link', { name: 'See the report' })).toHaveAttribute('href', '/report/demo-live-bicep-0001')
  await expect(page.getByRole('button', { name: 'Start next set' })).toBeVisible()
  // 一組結束就關相機
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => (v.srcObject as MediaStream | null)?.active ?? false)).toBe(false)
  await page.screenshot({ path: testInfo.outputPath('live-ended.png') })

  const rec = await recorded(page)
  expect(rec.states).toEqual(['Ready', 'Connecting…', 'Connected', 'Set finished'])
  // 不收音守門：每次開相機都明講 audio: false
  expect(rec.gum.length).toBeGreaterThan(0)
  for (const c of rec.gum) expect(c.audio).toBe(false)
  expect(errors).toEqual([])
})

test('相機被擋：顯示說明與「改用影片上傳」，不當掉', async ({ page }) => {
  await record(page, { denyCamera: true })
  await page.goto('/live')
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByRole('alert')).toContainText('The camera is blocked')
  await expect(page.getByRole('link', { name: 'Upload a video instead' })).toHaveAttribute('href', '/upload')
  await expect(page.getByTestId('live-state')).toHaveText('Ready')
})

test('按停止：狀態變成已停止', async ({ page }) => {
  await record(page)
  await page.goto('/live?speed=0.5')
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByTestId('live-state')).toHaveText('Connected')
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByTestId('live-state')).toHaveText('Stopped')
  await expect(page.getByTestId('live-state')).toHaveAttribute('data-state', 'ended')
})

/** 模擬手機切到背景／回前景（改 document.visibilityState 並發 visibilitychange）。 */
async function setVisibility(page: Page, state: 'hidden' | 'visible') {
  await page.evaluate((state) => {
    Object.defineProperty(document, 'visibilityState', { value: state, configurable: true })
    document.dispatchEvent(new Event('visibilitychange'))
  }, state)
}

test('切到背景：停送影像、進重新連線；回前景：續接回到已連線，次數接著算', async ({ page }) => {
  await record(page)
  await page.goto('/live?fixture=bicep_curl_10reps&speed=2')
  await page.getByRole('button', { name: 'Start' }).click()
  const state = page.getByTestId('live-state')
  const count = page.getByTestId('live-count')
  await expect(count).toHaveText('2', { timeout: 10_000 })
  await setVisibility(page, 'hidden')
  await expect(state).toHaveText('Reconnecting…')
  await page.waitForTimeout(1500) // 背景時假傳輸停播：次數不動
  await expect(count).toHaveText('2')
  await setVisibility(page, 'visible')
  await expect(state).toHaveText('Connected')
  await expect(count).toHaveText('3', { timeout: 10_000 }) // 續接後接著播，不從 0 重來
  expect((await recorded(page)).states).toEqual(['Ready', 'Connecting…', 'Connected', 'Reconnecting…', 'Connected'])
})

test('同一頁接著做第二組：次數、提示上限重新算；結束後切分頁不會重開相機', async ({ page }) => {
  await record(page)
  await page.goto('/live?fixture=five_cues&speed=2')
  const state = page.getByTestId('live-state')
  const count = page.getByTestId('live-count')
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(state).toHaveText('Set finished', { timeout: 10_000 })
  await expect(page.getByTestId('stat-cues-dropped')).toHaveText('2')

  await page.getByRole('button', { name: 'Start next set' }).click()
  await expect(count).toHaveText('0')
  await expect(page.getByTestId('live-cue')).toHaveCount(0) // 上一組的提示清掉
  await expect(state).toHaveText('Set finished', { timeout: 10_000 })
  await expect(count).toHaveText('5')
  await expect(page.getByTestId('stat-cues-dropped')).toHaveText('2') // 不是 4：每組各自算

  const before = (await recorded(page)).gum.length
  expect(before).toBe(2)
  await setVisibility(page, 'hidden')
  await setVisibility(page, 'visible')
  await page.waitForTimeout(300)
  expect((await recorded(page)).gum.length).toBe(before)
  await expect(state).toHaveText('Set finished')
})
