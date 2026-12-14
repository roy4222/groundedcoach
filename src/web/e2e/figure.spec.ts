/// <reference lib="dom" />
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'

/**
 * ROY-760：小人元件（components/figure/Figure）與選動作元件（ExercisePicker），開發用展示頁 /dev/figure。
 *
 * 真後端的目錄是 5 個可用動作＋ lunge、squat、wall_push_up 即將推出；mock 的範例檔（contracts/fixtures/catalog/exercises.json）
 * 只有彎舉可用（合約測試定死）。所以「5 張卡」這支照後端 catalog.entries() 的規則，從動作資料夾組出真後端會回的目錄，
 * 用 page.route 回給畫面；另一支不攔，驗 mock 原樣也能跑。
 */

type Entry = { id: string; status: string; name: { en: string; zh: string }; motion_id: string | null }

const EXERCISES = join(import.meta.dirname, '../../groundedcoach/exercises')

/** 同 src/groundedcoach/exercises/catalog.py 的 entries()：有 rules.json 的資料夾（排序），有 catalog.json 用它，沒有就是 coming_soon。 */
function backendCatalog(): { exercises: Entry[] } {
  const ids = readdirSync(EXERCISES, { withFileTypes: true })
    .filter((d) => d.isDirectory() && existsSync(join(EXERCISES, d.name, 'rules.json')))
    .map((d) => d.name)
    .sort()
  const entry = (id: string) => {
    const file = join(EXERCISES, id, 'catalog.json')
    if (existsSync(file)) return { id, ...JSON.parse(readFileSync(file, 'utf8')) }
    const empty = { camera: null, cues: [], common_errors: [], rest_sec_by_level: null, motion_id: null }
    return { id, name: { en: id, zh: id }, status: 'coming_soon', ...empty }
  }
  return { exercises: ids.map(entry) }
}

const CARD = '[role="button"][data-exercise]'

for (const viewport of [
  { width: 390, height: 844 },
  { width: 1440, height: 900 },
]) {
  test(`真後端的目錄（${viewport.width}）：5 張卡各一個小人、沒有 lunge、squat 和 wall_push_up、沒有巢狀 button；點卡片呼叫 onPick`, async ({ page }, info) => {
    await page.setViewportSize(viewport)
    const catalog = backendCatalog()
    const available = catalog.exercises.filter((e) => e.status === 'available').map((e) => e.id)
    const soon = catalog.exercises.filter((e) => e.status === 'coming_soon').map((e) => e.id)
    // 前提（Spec）：5 個可用動作，lunge、squat、wall_push_up 是即將推出（ROY-785 上架前）；後端資料夾改了，這裡先紅，不是畫面的錯
    expect(available).toHaveLength(5)
    expect(soon).toEqual(['lunge', 'squat', 'wall_push_up'])
    await page.route('**/api/exercises', (route) => route.fulfill({ json: catalog }))

    await page.goto('/dev/figure')
    const picker = page.getByTestId('exercise-picker')
    const cards = picker.locator(CARD)
    await expect(cards.first()).toBeVisible() // 清單一次畫完：有第一張就是載入好了，底下的「沒有」才有意義
    for (const id of soon) await expect(picker.locator(`[data-exercise="${id}"]`), `即將推出的 ${id} 不該有卡`).toHaveCount(0)
    await expect(cards).toHaveCount(5)
    expect(await cards.evaluateAll((els) => els.map((el) => el.getAttribute('data-exercise')))).toEqual(available)
    for (const card of await cards.all()) await expect(card.locator('[data-figure]')).toHaveCount(1)
    await expect(page.locator('button button')).toHaveCount(0)
    // 卡上的小人不能點、不能用鍵盤跳到：卡片裡唯一能互動的是卡片本身
    await expect(picker.locator('[data-figure][inert]')).toHaveCount(5)
    // 整頁 6 個小人（5 張卡＋1 個大的）＝Spec 的上限；有動作檔的才開 WebGL 畫布
    await expect(page.locator('[data-figure]')).toHaveCount(6)
    expect(await page.locator('canvas').count()).toBeLessThanOrEqual(6)
    // 有動作檔的（彎舉）卡上的小人真的畫出來
    await expect(picker.locator('[data-figure="bicep_curl"] [data-testid="exercise-preview"][data-state="ready"]')).toBeVisible()
    await expect(picker.locator('[data-exercise="bicep_curl"] [data-testid="picker-views"]')).toHaveText('Film from: Side / 45° angle')

    // 點卡片 → onPick 帶動作代號；大小人跟著換
    const picked = page.getByTestId('picked')
    await expect(picked).toHaveText('nothing yet')
    await picker.locator('[data-exercise="shoulder_press"]').click()
    await expect(picked).toHaveText('shoulder_press')
    await expect(page.locator('[data-figure="shoulder_press"]:not([inert])')).toHaveCount(1)
    // 鍵盤：卡片聚焦後按 Enter、空白鍵也算選
    await picker.locator('[data-exercise="lateral_raise"]').press('Enter')
    await expect(picked).toHaveText('lateral_raise')
    await picker.locator('[data-exercise="bicep_curl"]').press(' ')
    await expect(picked).toHaveText('bicep_curl')

    // 大小人沿用 3D 元件的行為：點一下放大，Esc 縮回
    const big = page.locator('[data-figure="bicep_curl"]:not([inert]) [data-testid="exercise-preview"]')
    await expect(big).toHaveAttribute('data-state', 'ready')
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({ path: info.outputPath(`figure-${viewport.width}.png`), fullPage: true })
    await big.click()
    await expect(big).toHaveAttribute('data-enlarged', 'true')
    await page.keyboard.press('Escape')
    await expect(big).toHaveAttribute('data-enlarged', 'false')

    // 中文：動作中文名、拍攝角度
    await page.goto('/settings')
    await page.getByRole('radio', { name: '中文' }).check()
    await page.goto('/dev/figure')
    const curl = page.getByTestId('exercise-picker').locator('[data-exercise="bicep_curl"]')
    await expect(curl).toContainText(catalog.exercises.find((e) => e.id === 'bicep_curl')!.name.zh)
    await expect(curl.getByTestId('picker-views')).toHaveText('拍攝角度：側面／斜 45°')
  })
}

test('mock 原樣：只列 mock 目錄裡可用的動作，即將推出的不列', async ({ page }) => {
  const { exercises } = (await (await page.request.get('/api/exercises')).json()) as { exercises: Entry[] }
  const available = exercises.filter((e) => e.status === 'available').map((e) => e.id)
  const soon = exercises.filter((e) => e.status !== 'available').map((e) => e.id)
  expect(soon.length, 'mock 目錄沒有即將推出的動作，這支就驗不到過濾').toBeGreaterThan(0)

  await page.goto('/dev/figure')
  const cards = page.getByTestId('exercise-picker').locator(CARD)
  await expect(cards.first()).toBeVisible()
  for (const id of soon) await expect(page.locator(`[data-exercise="${id}"]`), `即將推出的 ${id} 不該有卡`).toHaveCount(0)
  await expect(cards).toHaveCount(available.length)
  expect(await cards.evaluateAll((els) => els.map((el) => el.getAttribute('data-exercise')))).toEqual(available)
  await expect(page.locator('button button')).toHaveCount(0)
})
