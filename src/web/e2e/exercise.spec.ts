import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

// 動作說明＋手機怎麼擺（mock：同源 Worker 回合約範例檔）。截圖存在 test-results/ 底下（PR 附圖用）。
const SIZES = [
  { width: 390, height: 844 },
  { width: 1280, height: 800 },
]

function noErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  return errors
}

// src/preview/ 底下還有 3D 人偶的其他檔：只動這一個檔，不動資料夾。
const PREVIEW_FILE = fileURLToPath(new URL('../src/preview/ExercisePreview.tsx', import.meta.url))
const FAKE_MARK = '// e2e 暫放的假元件'

/** 有沒有真的 3D 元件檔。上次中斷留下的假元件不算，先刪掉。 */
function realPreview(): boolean {
  if (!existsSync(PREVIEW_FILE)) return false
  if (!readFileSync(PREVIEW_FILE, 'utf8').startsWith(FAKE_MARK)) return true
  rmSync(PREVIEW_FILE, { force: true })
  return false
}

/** 第一次進站會跳背景表單（步驟 1），這裡先按「稍後再填」。 */
async function skipProfile(page: Page) {
  await page.getByRole('dialog').getByRole('button', { name: 'Later' }).click()
}

for (const viewport of SIZES) {
  test(`從首頁選動作：要領、常見錯誤、建議視角與入鏡要求都在（${viewport.width}×${viewport.height}）`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport)
    const errors = noErrors(page)
    await page.goto('/')
    await skipProfile(page)
    await page.getByRole('link', { name: /Dumbbell biceps curl/ }).click()
    await expect(page).toHaveURL(/\/exercise\/bicep_curl$/)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Dumbbell biceps curl')

    // 內容都來自目錄（mock 回 contracts/fixtures/catalog/exercises.json）：期望值也從同一個端點讀，範例改字不用改測試
    type Text = { en: string; zh: string }
    const catalog = (await (await page.request.get('/api/exercises')).json()) as {
      exercises: { id: string; cues: Text[]; common_errors: { label: Text }[]; camera: { tips: Text } }[]
    }
    const curl = catalog.exercises.find((e) => e.id === 'bicep_curl')!
    await expect(page.getByTestId('cues').getByRole('listitem')).toHaveText(curl.cues.map((c) => c.en))
    const mistakes = page.getByTestId('common-errors').getByRole('listitem')
    await expect(mistakes).toHaveCount(curl.common_errors.length)
    for (const [i, e] of curl.common_errors.entries()) await expect(mistakes.nth(i)).toContainText(e.label.en)
    // 標準（GET /api/exercises/{id}/standards）：每個錯誤從哪些角度判斷、出處連結
    await expect(mistakes.first()).toContainText('Checked from: the side or a 45° angle')
    await expect(mistakes.last()).toContainText('Checked from: the side, a 45° angle, or the front')
    await expect(mistakes.first().getByRole('link', { name: /Source: arxiv\.org/ })).toHaveAttribute('href', 'https://arxiv.org/abs/2006.11718')
    await expect(page.locator('[data-rule-id="elbow_flare"]')).toContainText('Checked from: the front')

    // 手機怎麼擺：單獨入鏡、側面或斜 45 度、頭髖腳都要入鏡
    await expect(page.getByText('Only you in the frame.', { exact: false })).toBeVisible()
    await expect(page.getByTestId('camera-views')).toHaveText('Film from: the side or a 45° angle')
    await expect(page.getByTestId('camera-parts')).toHaveText('Keep in frame: head, hips, and feet')
    await expect(page.getByTestId('camera-tips')).toHaveText(curl.camera.tips.en)
    // 使用者自己選動作；下一步帶著動作去上傳或錄影
    await expect(page.getByRole('link', { name: 'Upload a video' })).toHaveAttribute('href', '/upload?exercise=bicep_curl')
    await expect(page.getByRole('link', { name: 'Record now' })).toHaveAttribute('href', '/capture?exercise=bicep_curl')
    await expect(page.getByTestId('preview-slot')).toBeVisible()
    // 3D 元件還沒接上時是占位框；接上後由那張票自己的測試驗畫面
    if (!realPreview()) await expect(page.getByTestId('preview-placeholder')).toBeVisible()
    await page.screenshot({ path: testInfo.outputPath(`exercise-${viewport.width}.png`), fullPage: true })
    expect(errors).toEqual([])
  })
}

test('文字來自資料：把目錄範例的鏡頭提示改掉，畫面跟著變', async ({ page }) => {
  await page.route('**/api/exercises', async (route) => {
    const response = await route.fetch()
    const json = await response.json()
    const curl = json.exercises.find((e: { id: string }) => e.id === 'bicep_curl')
    curl.camera = {
      views: ['front'],
      must_include: ['head', 'feet'],
      tips: { en: 'TEST tip: phone on a shelf, facing you.', zh: '測試提示：手機放架上、面對你。' },
    }
    curl.cues[0].en = 'TEST cue from data'
    await route.fulfill({ response, json })
  })
  await page.goto('/exercise/bicep_curl')
  await skipProfile(page)
  await expect(page.getByTestId('camera-tips')).toHaveText('TEST tip: phone on a shelf, facing you.')
  await expect(page.getByTestId('camera-views')).toHaveText('Film from: the front')
  await expect(page.getByTestId('camera-parts')).toHaveText('Keep in frame: head and feet')
  await expect(page.getByTestId('cues').getByRole('listitem').first()).toHaveText('TEST cue from data')

  // 切中文：同一份資料的中文欄位
  await page.goto('/settings')
  await page.getByRole('radio', { name: '中文' }).check()
  await page.goto('/exercise/bicep_curl')
  await expect(page.getByTestId('camera-tips')).toHaveText('測試提示：手機放架上、面對你。')
  await expect(page.getByTestId('camera-views')).toHaveText('拍攝角度：正面')
  await expect(page.getByTestId('camera-parts')).toHaveText('要入鏡：頭和腳')
})

test('守門：「即將推出」的動作直接開網址會被擋回首頁；沒有的動作也回首頁；可用的進得去', async ({ page }) => {
  // 「即將推出」的動作從目錄挑第一個（範例檔改了哪些動作開放，不用改測試）
  const { exercises } = (await (await page.request.get('/api/exercises')).json()) as {
    exercises: { id: string; status: string; name: { en: string } }[]
  }
  const soon = exercises.find((e) => e.status !== 'available')!
  expect(soon).toBeDefined()
  await page.goto(`/exercise/${soon.id}`)
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByTestId('exercises-coming-soon')).toContainText(soon.name.en)

  await page.goto('/exercise/no_such_exercise')
  await expect(page).toHaveURL(/\/$/)

  await page.goto('/exercise/bicep_curl')
  await expect(page).toHaveURL(/\/exercise\/bicep_curl$/)
  await expect(page.getByTestId('cues')).toBeVisible()
})

test('標準讀不到：錯誤清單照樣顯示，另外提示讀不到判斷角度與出處；再試一次就補上', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route('**/api/exercises/*/standards', (route) => route.fulfill({ status: 503, json: { error: { code: 'unavailable', message: 'down' } } }))
  await page.goto('/exercise/bicep_curl')
  await skipProfile(page)
  const alert = page.getByTestId('standards-error')
  await expect(alert).toContainText("Couldn't load the viewing angles and sources")
  await expect(page.getByTestId('common-errors').getByRole('listitem').first()).toBeVisible()
  await expect(page.getByTestId('common-errors')).not.toContainText('Checked from')

  await page.unroute('**/api/exercises/*/standards')
  await alert.getByRole('button', { name: 'Try again' }).click()
  await expect(alert).toHaveCount(0)
  await expect(page.getByTestId('common-errors').getByRole('listitem').first()).toContainText('Checked from: the side or a 45° angle')
  expect(errors).toEqual([])
})

test('3D 預覽位：沒有元件檔時顯示占位框、不報錯；放一個假的元件後換成它', async ({ page }) => {
  // 真的 3D 元件接上後，「沒有元件檔」的前提不成立；不覆寫、不刪它，這條跳過
  test.skip(realPreview(), 'src/preview/ExercisePreview.tsx 已存在（3D 元件已接上），這條只驗沒有元件檔的情境')
  const errors = noErrors(page)
  await page.goto('/exercise/bicep_curl')
  await skipProfile(page)
  const slot = page.getByTestId('preview-slot')
  await expect(slot.getByTestId('preview-placeholder')).toHaveText('A 3D demo of this exercise is coming soon.')
  // 點一個常見錯誤：預覽位切到錯誤版（rule_id 之後對到 D9a3 的 3D 錯誤版）
  await page.getByRole('button', { name: /Upper arm moves too much/ }).click()
  await expect(slot).toHaveAttribute('data-mode', 'error')
  await expect(slot.getByTestId('preview-placeholder')).toHaveText('A 3D demo of this mistake is coming soon.')
  expect(errors).toEqual([])

  try {
    mkdirSync(fileURLToPath(new URL('../src/preview/', import.meta.url)), { recursive: true })
    writeFileSync(
      PREVIEW_FILE,
      `${FAKE_MARK}（exercise.spec.ts 跑完會刪掉）\nexport default function ExercisePreview(p: { exerciseId: string; mode: string; size: string; ruleId?: string }) {\n  return <div data-testid="fake-preview">{[p.exerciseId, p.mode, p.size, p.ruleId ?? '-'].join(' ')}</div>\n}\n`,
    )
    // dev server 要一點時間發現新檔：重新整理到看見假元件為止
    await expect(async () => {
      await page.reload()
      await expect(slot.getByTestId('fake-preview')).toHaveText('bicep_curl demo lg -', { timeout: 2_000 })
    }).toPass({ timeout: 30_000 })
    await expect(slot.getByTestId('preview-placeholder')).toHaveCount(0)
    await page.getByRole('button', { name: /Upper arm moves too much/ }).click()
    await expect(slot.getByTestId('fake-preview')).toHaveText('bicep_curl error lg upper_arm_swing')
  } finally {
    rmSync(PREVIEW_FILE, { force: true })
  }
})
