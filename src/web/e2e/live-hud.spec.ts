/// <reference lib="dom" />
// ↑ page.evaluate／addInitScript 裡的程式跑在瀏覽器：要 DOM 型別（tsconfig.node.json 只有 ES2023）。
import { expect, test, type Page } from '@playwright/test'

// 大字次數與提示：Chromium 假相機＋假傳輸（重播 C1f 的範例時間軸；five_cues 是 src/features/live/fixtures/ 前端自己的）。
test.use({
  permissions: ['camera'],
  launchOptions: { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] },
})

type Seen = { counts: string[]; cues: { key: string; rule: string; text: string }[] }

/** 開頁前裝好：記下次數出現過的每個值、出現過的每則提示（提示會淡出消失，事後看不到）。 */
async function record(page: Page, lang: 'en' | 'zh' = 'en') {
  await page.addInitScript((lang) => {
    localStorage.setItem('gc.settings.lang', JSON.stringify(lang))
    const seen = { counts: [] as string[], cues: [] as { key: string; rule: string; text: string }[] }
    ;(window as unknown as { __seen: typeof seen }).__seen = seen
    new MutationObserver(() => {
      const count = document.querySelector('[data-testid="live-count"]')?.textContent
      if (count && seen.counts.at(-1) !== count) seen.counts.push(count)
      for (const el of document.querySelectorAll<HTMLElement>('[data-testid="live-cue"]')) {
        const key = el.dataset.cueKey!
        if (!seen.cues.some((c) => c.key === key))
          seen.cues.push({ key, rule: el.dataset.ruleId!, text: el.textContent ?? '' })
      }
    }).observe(document, { subtree: true, childList: true, characterData: true })
  }, lang)
}

const seen = (page: Page) => page.evaluate(() => (window as unknown as { __seen: Seen }).__seen)

test('範例 10 下：次數一下一下跳到 10；2 則提示全部顯示；字高至少佔畫面高度 15%', async ({ page }, testInfo) => {
  await record(page)
  await page.goto('/live?fixture=bicep_curl_10reps&speed=4')
  await page.getByRole('button', { name: 'Start' }).click()
  const count = page.getByTestId('live-count')
  await expect(count).toHaveText('3')
  await page.screenshot({ path: testInfo.outputPath('hud-390x844.png') })

  // 390×844（playwright.config 的預設）下量次數元素的高度
  const box = await count.boundingBox()
  const viewport = page.viewportSize()!
  expect(viewport).toEqual({ width: 390, height: 844 })
  expect(box!.height / viewport.height).toBeGreaterThanOrEqual(0.15)

  await expect(page.getByTestId('live-state')).toHaveText('Set finished', { timeout: 15_000 })
  await expect(count).toHaveText('10')
  const s = await seen(page)
  expect(s.counts).toEqual(['0', '1', '2', '3', '4', '5', '6', '7', '8', '9', '10'])
  expect(s.cues.map((c) => c.rule)).toEqual(['trunk_swing', 'upper_arm_swing'])
  await expect(page.getByTestId('stat-cues-dropped')).toHaveText('0')
  testInfo.annotations.push({ type: 'count-height', description: `${box!.height}px / ${viewport.height}px` })
})

test('提示照介面語言顯示（中文），出現幾秒後淡出', async ({ page }, testInfo) => {
  await record(page, 'zh')
  await page.goto('/live?fixture=bicep_curl_10reps&speed=4')
  await page.getByRole('button', { name: '開始' }).click()
  const cue = page.locator('[data-testid="live-cue"][data-rule-id="upper_arm_swing"]')
  await expect(cue).toHaveText('上臂晃動過大，手肘貼緊身體', { timeout: 10_000 })
  const shownAt = Date.now()
  await page.screenshot({ path: testInfo.outputPath('hud-cue-zh.png') })
  await page.waitForTimeout(1500)
  await expect(cue).toBeVisible() // 1.5 秒後還在
  await expect(cue).toHaveCount(0, { timeout: 8000 }) // 淡出後拿掉
  const visibleMs = Date.now() - shownAt
  expect(visibleMs).toBeGreaterThan(3000)
  testInfo.annotations.push({ type: 'cue-visible-ms', description: String(visibleMs) })
})

test('上限守門：一組 5 則提示，畫面只顯示 3 則，其餘計數丟棄', async ({ page }, testInfo) => {
  await record(page)
  await page.goto('/live?fixture=five_cues&speed=1')
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByTestId('live-state')).toHaveText('Set finished', { timeout: 15_000 })
  await expect(page.getByTestId('live-count')).toHaveText('5')
  const s = await seen(page)
  expect(s.cues.map((c) => c.rule)).toEqual(['upper_arm_swing', 'trunk_swing', 'eccentric_fast'])
  await expect(page.getByTestId('stat-cues-dropped')).toHaveText('2')
  await page.getByText('Connection').click()
  await page.screenshot({ path: testInfo.outputPath('hud-cap.png'), fullPage: true })
})

// D8a6（ROY-628）的休息倒數還沒合併：合併後把這個改成 test，看倒數自動出現。
// 現在由 src/features/live/cues/rest_handoff.test.ts 驗「一組做完發一次 D8a1 的 set_end 事件」。
test.fixme('set_end 後休息倒數自動開始（等 D8a6）', async () => {})
