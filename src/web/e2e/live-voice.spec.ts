/// <reference lib="dom" />
import { expect, test, type Page } from '@playwright/test'

// D8d5 步驟 1：即時模式的語音提示。Chromium 假相機＋假傳輸（重播 C1f 的 bicep_curl_10reps：第 1 下在 3.8 秒）。
// speechSynthesis 換成記錄器（headless 沒有聲音）；getUserMedia 包一層，記下每次開的相機軌，好模擬 WebKit 218815 的靜音。
test.use({ launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] } })

type Spoken = { text: string; lang: string }
declare global {
  interface Window {
    __spoken: Spoken[]
    __tracks: MediaStreamTrack[]
  }
}

async function openLive(page: Page, lang: 'en' | 'zh' = 'en') {
  await page.addInitScript((lang) => {
    localStorage.setItem('gc.settings.lang', JSON.stringify(lang))
    window.__spoken = []
    window.__tracks = []
    const synth = {
      speak(u: SpeechSynthesisUtterance) {
        window.__spoken.push({ text: u.text, lang: u.lang })
        setTimeout(() => u.onstart?.call(u, new Event('start') as SpeechSynthesisEvent), 10)
      },
      cancel() {},
      getVoices: () => [],
    }
    Object.defineProperty(window, 'speechSynthesis', { value: synth, configurable: true })
    const gum = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async (c) => {
      const stream = await gum(c)
      window.__tracks.push(...stream.getVideoTracks())
      return stream
    }
  }, lang)
  await page.goto('/live')
}

const start = (page: Page) => page.getByRole('button', { name: /^(start|開始)$/i }).click()
const spoken = (page: Page) => page.evaluate(() => window.__spoken.map((s) => s.text))

test('預設關：整段不呼叫語音', async ({ page }) => {
  await openLive(page)
  await start(page)
  await expect(page.getByRole('button', { name: 'Voice: off' })).toHaveAttribute('aria-pressed', 'false')
  await page.waitForTimeout(4500) // 過了第 1 下（3.8 秒）
  expect(await spoken(page)).toEqual([])
})

test('點開後唸次數；語音後 2 秒內相機軌被靜音：停語音、顯示原因、重開相機', async ({ page }) => {
  test.setTimeout(30_000)
  await openLive(page)
  await start(page) // 語音開關跟著即時場次出現；第 1 下在 3.8 秒
  await page.getByRole('button', { name: 'Voice: off' }).click()
  await expect(page.getByRole('button', { name: 'Voice: on' })).toBeVisible()
  await expect.poll(() => spoken(page), { timeout: 8000 }).toEqual(['Voice on', '1'])
  expect(await page.evaluate(() => window.__tracks.length)).toBe(1)

  // 模擬 WebKit 218815：講完 1 秒內相機軌被靜音
  await page.evaluate(() => window.__tracks[0]!.dispatchEvent(new Event('mute')))
  await expect(page.getByRole('status').filter({ hasText: 'interrupted the camera' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Voice: off' })).toBeVisible()
  await expect.poll(() => page.evaluate(() => window.__tracks.length)).toBe(2) // 重開了相機

  await page.waitForTimeout(3000) // 第 2 下（6.4 秒）過了也不再講
  expect(await spoken(page)).toEqual(['Voice on', '1'])
  await page.screenshot({ path: test.info().outputPath('voice-blocked.png') })
})

test('沒被靜音：語音照常唸下去', async ({ page }) => {
  test.setTimeout(30_000)
  await openLive(page)
  await start(page)
  await page.getByRole('button', { name: 'Voice: off' }).click()
  await expect.poll(() => spoken(page), { timeout: 12_000 }).toEqual(['Voice on', '1', '2', '3'])
  expect(await page.evaluate(() => window.__tracks.length)).toBe(1)
})

test('語言跟著介面：中文介面唸中文、用 zh-TW', async ({ page }) => {
  await openLive(page, 'zh')
  await start(page)
  await page.getByRole('button', { name: '語音：關' }).click()
  await expect.poll(() => page.evaluate(() => window.__spoken)).toEqual([{ text: '語音開了', lang: 'zh-TW' }])
})
