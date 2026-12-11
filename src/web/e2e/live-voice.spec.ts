/// <reference lib="dom" />
// ↑ page.evaluate／addInitScript 裡的程式跑在瀏覽器：要 DOM 型別（tsconfig.node.json 只有 ES2023）。
import { expect, test, type Page } from '@playwright/test'

// D8d5 步驟 1：即時模式的語音提示。D8d1 的即時頁＋Chromium 假相機＋假傳輸（重播 src/features/live/fixtures/）。
// speechSynthesis 換成記錄器（headless 沒有聲音）；getUserMedia 包一層，記下每次開的相機軌，好模擬 WebKit 218815 的靜音。
test.use({
  permissions: ['camera'],
  launchOptions: { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] },
})

type Spoken = { text: string; lang: string }
declare global {
  interface Window {
    __spoken: Spoken[]
    __tracks: MediaStreamTrack[]
  }
}

async function openLive(page: Page, query: string, lang: 'en' | 'zh' = 'en', voicePref?: 'on') {
  await page.addInitScript(([lang, voicePref]) => {
    localStorage.setItem('gc.settings.lang', JSON.stringify(lang))
    if (voicePref) localStorage.setItem('gc.live.voice', voicePref)
    window.__spoken = []
    window.__tracks = []
    const synth = {
      speak(u: SpeechSynthesisUtterance) {
        window.__spoken.push({ text: u.text, lang: u.lang })
        setTimeout(() => u.onstart?.call(u, new Event('start') as SpeechSynthesisEvent), 10)
        setTimeout(() => u.onend?.call(u, new Event('end') as SpeechSynthesisEvent), 300)
      },
      cancel() {},
      speaking: false,
      pending: false,
      getVoices: () => [],
    }
    Object.defineProperty(window, 'speechSynthesis', { value: synth, configurable: true })
    const md = navigator.mediaDevices
    const gum = md.getUserMedia.bind(md)
    md.getUserMedia = async (c?: MediaStreamConstraints) => {
      const stream = await gum(c)
      window.__tracks.push(...stream.getVideoTracks())
      return stream
    }
  }, [lang, voicePref] as const)
  await page.goto(`/live?${query}`)
}

const start = (page: Page) => page.getByRole('button', { name: /^(Start|開始)$/ }).click()
const spoken = (page: Page) => page.evaluate(() => window.__spoken.map((s) => s.text))
const tracks = (page: Page) => page.evaluate(() => window.__tracks.length)
const state = (page: Page) => page.getByTestId('live-state')
/** 語音開關：名稱固定，開關狀態看 aria-pressed */
const voice = (page: Page, lang: 'en' | 'zh' = 'en') =>
  page.getByRole('button', { name: lang === 'en' ? 'Voice cues' : '語音提示', exact: true })

const TEN_REPS_EN = [
  'Voice on',
  '1', '2', '3', 'Keep your upper arm still',
  '4', '5', '6', "Don't swing your body",
  '7', '8', 'Lower the weight slower',
  '9', '10', 'Set done. 10 reps.',
]

test('預設關：整組做完都不呼叫語音', async ({ page }) => {
  await openLive(page, 'fixture=ten_reps&speed=4')
  await expect(voice(page)).toHaveAttribute('aria-pressed', 'false')
  await start(page)
  await expect(state(page)).toHaveText('Set finished', { timeout: 15_000 })
  expect(await spoken(page)).toEqual([])
})

test('記得開過、還沒點過畫面：按開關關掉時不會先講一句', async ({ page }) => {
  await openLive(page, 'fixture=ten_reps&speed=4', 'en', 'on')
  await expect(voice(page)).toHaveAttribute('aria-pressed', 'true')
  await voice(page).click()
  await expect(voice(page)).toHaveAttribute('aria-pressed', 'false')
  await start(page)
  await expect(state(page)).toHaveText('Set finished', { timeout: 15_000 })
  expect(await spoken(page)).toEqual([])
})

test('點開後唸次數、3 則提示、一組結束；沒被靜音就一路唸完、不重開相機', async ({ page }, testInfo) => {
  await openLive(page, 'fixture=ten_reps&speed=4')
  await voice(page).click()
  await expect(voice(page)).toHaveAttribute('aria-pressed', 'true')
  await start(page)
  await expect(state(page)).toHaveText('Set finished', { timeout: 15_000 })
  expect(await spoken(page)).toEqual(TEN_REPS_EN)
  expect(await tracks(page)).toBe(1)
  await page.screenshot({ path: testInfo.outputPath('voice-on.png') })
})

test('一組 5 則提示：語音只唸 3 則', async ({ page }) => {
  await openLive(page, 'fixture=five_cues&speed=2')
  await voice(page).click()
  await start(page)
  await expect(state(page)).toHaveText('Set finished', { timeout: 15_000 })
  const cues = (await spoken(page)).filter((s) => !/^\d+$/.test(s) && s !== 'Voice on' && !s.startsWith('Set done'))
  expect(cues).toEqual(['Keep your upper arm still', "Don't swing your body", 'Lower the weight slower'])
})

test('語言跟著介面：中文介面唸中文、用 zh-TW', async ({ page }) => {
  await openLive(page, 'fixture=ten_reps&speed=4', 'zh')
  await voice(page, 'zh').click()
  await start(page)
  await expect(state(page)).toHaveText('這組做完了', { timeout: 15_000 })
  const all = await page.evaluate(() => window.__spoken)
  expect(all.every((s) => s.lang === 'zh-TW')).toBe(true)
  expect(all.map((s) => s.text)).toEqual(
    expect.arrayContaining(['語音開了', '1', '上臂不要前後晃', '這組結束，10 下。']),
  )
})

test('語音後 2 秒內相機軌被靜音：停語音、顯示原因、重開相機並接回；文字提示照常', async ({ page }, testInfo) => {
  test.setTimeout(50_000)
  await openLive(page, 'fixture=ten_reps&speed=1')
  await voice(page).click()
  await start(page)
  await expect.poll(() => spoken(page), { timeout: 8000 }).toEqual(['Voice on', '1']) // 第 1 下在 1.5 秒
  expect(await tracks(page)).toBe(1)

  // 模擬 WebKit 218815：講完不到 1 秒相機軌被靜音
  await page.evaluate(() => window.__tracks[0]!.dispatchEvent(new Event('mute')))
  await expect(page.getByRole('status').filter({ hasText: 'interrupted the camera' })).toBeVisible()
  await expect(voice(page)).toHaveAttribute('aria-pressed', 'false')
  await expect.poll(() => tracks(page)).toBe(2) // 重開了相機
  const video = page.getByTestId('live-video')
  await expect
    .poll(() => video.evaluate((v: HTMLVideoElement) => (v.srcObject as MediaStream | null)?.getVideoTracks()[0]?.readyState))
    .toBe('live')
  expect(await page.evaluate(() => window.__tracks[0]!.readyState)).toBe('ended') // 舊的關掉了
  await expect(state(page)).toHaveAttribute('data-state', 'live', { timeout: 5000 }) // 接回這一組

  // 之後不再講話；重大錯誤照樣用文字顯示
  await expect(page.locator('[data-testid="live-cue"][data-rule-id="upper_arm_swing"]')).toBeVisible({ timeout: 10_000 })
  expect(await spoken(page)).toEqual(['Voice on', '1'])
  await page.screenshot({ path: testInfo.outputPath('voice-blocked.png') })
  // 進行中原因只顯示幾秒，不一直蓋著大字次數
  await expect(page.getByRole('status').filter({ hasText: 'interrupted the camera' })).toBeHidden({ timeout: 8000 })
  await expect(state(page)).toHaveAttribute('data-state', 'live')

  // 記在這台：重新整理後預設關、照樣顯示原因
  await page.reload()
  await expect(voice(page)).toHaveAttribute('aria-pressed', 'false')
  await expect(page.getByRole('status').filter({ hasText: 'interrupted the camera' })).toBeVisible()
})
