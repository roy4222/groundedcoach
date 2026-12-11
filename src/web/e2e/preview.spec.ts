/// <reference lib="dom" />
// page.evaluate 裡的程式跑在瀏覽器，要 DOM 的型別。
import { existsSync } from 'node:fs'
import { expect, type Locator, type Page, test } from '@playwright/test'

// ROY-653：彎舉 3D 示範。/preview 是獨立示範頁；/preview-dev.html 是開發頁（可以停在某個進度、關掉轉台）。

const READY = '[data-testid="exercise-preview"][data-state="ready"]'
/** 引擎的背景色（engine.ts BACKGROUND_COLOR）。 */
const BACKGROUND = [0xf1, 0xf0, 0xec]

/** 在瀏覽器裡解開截圖，數「不是背景色」與「很紅」的像素各幾個（WebGL 畫布不能直接讀像素）。 */
async function pixelCounts(page: Page, target: Locator) {
  const png = (await target.screenshot()).toString('base64')
  return page.evaluate(
    async ({ png, bg }) => {
      const blob = await (await fetch(`data:image/png;base64,${png}`)).blob()
      const bitmap = await createImageBitmap(blob)
      const canvas = new OffscreenCanvas(bitmap.width, bitmap.height)
      const ctx = canvas.getContext('2d')
      if (!ctx) throw new Error('沒有 2d context')
      ctx.drawImage(bitmap, 0, 0)
      const { data } = ctx.getImageData(0, 0, bitmap.width, bitmap.height)
      let content = 0
      let red = 0
      for (let i = 0; i < data.length; i += 4) {
        const [r, g, b] = [data[i], data[i + 1], data[i + 2]]
        if (Math.abs(r - bg[0]) + Math.abs(g - bg[1]) + Math.abs(b - bg[2]) > 30) content++
        if (r > 170 && g < 90 && b < 90) red++
      }
      return { total: data.length / 4, content, red }
    },
    { png, bg: BACKGROUND },
  )
}

/** 等引擎多畫幾張（拖曳、換模式之後補畫一張用 requestAnimationFrame）。 */
const nextFrames = (page: Page) =>
  page.evaluate(() => new Promise<void>((r) => requestAnimationFrame(() => requestAnimationFrame(() => r()))))

test.describe('開發頁 /preview-dev.html', () => {
  test('錯誤版：上臂是紅色（比示範版多出一大片紅），截圖', async ({ page }, info) => {
    const shot = async (mode: 'demo' | 'error') => {
      await page.goto(`/preview-dev.html?move=bicep_curl&mode=${mode}&phase=0.5&spin=0&yaw=-60`)
      await page.locator('html[data-preview-ready="true"]').waitFor()
      const canvas = page.locator('#preview')
      await info.attach(`dev-${mode}.png`, { body: await canvas.screenshot(), contentType: 'image/png' })
      return pixelCounts(page, canvas)
    }
    const demo = await shot('demo')
    const error = await shot('error')
    console.log(`紅色像素：示範版 ${demo.red}、錯誤版 ${error.red}（畫布 ${error.total} 像素）`)
    expect(error.red).toBeGreaterThan(demo.red + 0.003 * error.total)
  })

  test('拖曳畫布後視角改變：不動時前後兩張一樣，橫向拖過去就不一樣', async ({ page }) => {
    await page.goto('/preview-dev.html?move=bicep_curl&phase=0.25&spin=0')
    await page.locator('html[data-preview-ready="true"]').waitFor()
    const canvas = page.locator('#preview')
    const before = await canvas.screenshot()
    await nextFrames(page)
    expect((await canvas.screenshot()).equals(before), '沒拖也變了：畫面不是靜止的，這個測試就沒意義').toBe(true)

    const box = await canvas.boundingBox()
    if (!box) throw new Error('畫布沒有位置')
    const y = box.y + box.height / 2
    await page.mouse.move(box.x + box.width / 2 - 60, y)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width / 2 + 60, y, { steps: 6 })
    await page.mouse.up()
    await nextFrames(page)
    expect((await canvas.screenshot()).equals(before)).toBe(false)
  })
})

test.describe('示範頁 /preview', () => {
  test('畫布有內容；可切錯誤版；點一下放大、再點縮回，始終只有一個 WebGL 畫面', async ({ page }, info) => {
    await page.goto('/preview?move=bicep_curl')
    const preview = page.locator(READY)
    await expect(preview).toBeVisible()
    await expect(preview).toHaveAttribute('data-mode', 'demo')
    await nextFrames(page)

    const pixels = await pixelCounts(page, preview.locator('canvas'))
    expect(pixels.content / pixels.total, '畫布幾乎全是背景色').toBeGreaterThan(0.05)
    const small = await preview.boundingBox()
    expect(small?.width).toBeCloseTo(240, 0)
    expect(small?.height).toBeCloseTo(240, 0)
    await info.attach('preview-240-demo.png', { body: await page.screenshot(), contentType: 'image/png' })

    await page.getByRole('button', { name: 'Common mistake' }).click()
    await expect(preview).toHaveAttribute('data-mode', 'error')
    await expect(preview).toHaveAttribute('data-rule-id', 'upper_arm_swing')
    await expect(preview).toContainText('Upper arms swing')
    await nextFrames(page)
    await info.attach('preview-240-error.png', { body: await page.screenshot(), contentType: 'image/png' })

    await preview.click()
    await expect(preview).toHaveAttribute('data-enlarged', 'true')
    const viewport = page.viewportSize()
    const big = await preview.boundingBox()
    expect(big?.width).toBeCloseTo(viewport?.width ?? 0, 0)
    expect(big?.height).toBeCloseTo(viewport?.height ?? 0, 0)
    await expect(page.locator('html')).toHaveAttribute('data-preview-engines', '1')
    await nextFrames(page)
    await info.attach('preview-enlarged-error.png', { body: await page.screenshot(), contentType: 'image/png' })

    await preview.click()
    await expect(preview).toHaveAttribute('data-enlarged', 'false')
    expect((await preview.boundingBox())?.width).toBeCloseTo(240, 0)
    await expect(page.locator('html')).toHaveAttribute('data-preview-engines', '1')
  })

  test('拖曳轉視角時不會放大；拖過之後用鍵盤（Enter）照樣能放大、Esc 縮回', async ({ page }) => {
    await page.goto('/preview?move=bicep_curl')
    const preview = page.locator(READY)
    await expect(preview).toBeVisible()
    const box = await preview.boundingBox()
    if (!box) throw new Error('畫布沒有位置')
    await page.mouse.move(box.x + 60, box.y + box.height / 2)
    await page.mouse.down()
    await page.mouse.move(box.x + 180, box.y + box.height / 2, { steps: 6 })
    await page.mouse.up()
    await expect(preview).toHaveAttribute('data-enlarged', 'false')

    await preview.focus()
    await page.keyboard.press('Enter')
    await expect(preview).toHaveAttribute('data-enlarged', 'true')
    await page.keyboard.press('Escape')
    await expect(preview).toHaveAttribute('data-enlarged', 'false')
  })

  test('網址帶 ?mode=error 一開始就是錯誤版；?fps=1 顯示更新率與循環秒數', async ({ page }) => {
    await page.goto('/preview?move=bicep_curl&mode=error&fps=1')
    await expect(page.locator(READY)).toHaveAttribute('data-mode', 'error')
    const panel = page.getByTestId('fps-panel')
    await expect(panel).toBeVisible()
    await expect(panel).toHaveAttribute('data-target-sec', '3')
    await expect.poll(async () => Number(await panel.getAttribute('data-avg-fps')), { timeout: 5000 }).toBeGreaterThan(5)
  })

  test('離開頁面時引擎 dispose（WebGL 畫面從 1 個變 0 個）', async ({ page }) => {
    await page.goto('/preview?move=bicep_curl')
    await expect(page.locator(READY)).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('data-preview-engines', '1')
    await page.getByRole('link', { name: 'Settings' }).click()
    await expect(page).toHaveURL(/\/settings$/)
    await expect(page.locator('html')).toHaveAttribute('data-preview-engines', '0')
  })

  test('沒有動作檔的動作顯示「還沒有 3D 示範」，不報錯', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.goto('/preview?move=no_such_move')
    await expect(page.locator('[data-testid="exercise-preview"][data-state="missing"]')).toBeVisible()
    expect(errors).toEqual([])
  })

  test.describe('直向滑動', () => {
    test.use({ hasTouch: true, isMobile: true })

    /** 用 Chromium 的觸控事件（跟手指一樣經過 touch-action 判斷），從畫布中間往上滑 250 px，回傳頁面捲了多少。 */
    async function swipeUpOnCanvas(page: Page): Promise<number> {
      await page.evaluate(() => window.scrollTo(0, 0))
      const box = await page.locator(`${READY} canvas`).boundingBox()
      if (!box) throw new Error('畫布沒有位置')
      const x = Math.round(box.x + box.width / 2)
      const y = Math.round(box.y + box.height / 2)
      const cdp = await page.context().newCDPSession(page)
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
      for (let i = 1; i <= 10; i++) {
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: y - i * 25 }] })
      }
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
      await cdp.detach()
      await page.waitForTimeout(300)
      return page.evaluate(() => window.scrollY)
    }

    test('在畫布上直向滑動仍能捲頁；對照：touch-action 改成 none 就捲不動（證明這條測得出來）', async ({ page }) => {
      await page.goto('/preview?move=bicep_curl')
      await expect(page.locator(READY)).toBeVisible()
      // 頁面下方墊高，確定有地方可以捲。
      await page.evaluate(() => {
        document.body.style.paddingBottom = '2000px'
      })
      const canvas = page.locator(`${READY} canvas`)
      await expect(canvas).toHaveCSS('touch-action', 'pan-y')
      expect(await swipeUpOnCanvas(page)).toBeGreaterThan(100)

      await canvas.evaluate((el) => {
        el.style.touchAction = 'none'
      })
      expect(await swipeUpOnCanvas(page)).toBeLessThan(5)
    })
  })
})

// D8a3（ROY-631）的 PreviewSlot 用 import.meta.glob 找 @/preview/ExercisePreview.tsx，有就自動換掉占位框。
// 它傳的是 size="lg"（尺寸代號，不是 px）和 ruleId（不是 errorId）：這條連介面一起驗。
// D8a3 還沒合併時沒有說明頁可測，這條會標 skip（不是過）；合併後自動跑。
const exercisePage = new URL('../src/features/exercise/route.tsx', import.meta.url)
const previewSlot = new URL('../src/components/PreviewSlot.tsx', import.meta.url)
test('動作說明頁的占位框自動換成 3D（D8a3 的 PreviewSlot）：吃它的尺寸代號，點常見錯誤就切錯誤版', async ({ page }, info) => {
  test.skip(!existsSync(exercisePage) || !existsSync(previewSlot), 'D8a3（ROY-631）還沒合併：沒有動作說明頁與 PreviewSlot')
  const pageErrors: string[] = []
  page.on('pageerror', (e) => pageErrors.push(e.message))
  await page.goto('/exercise/bicep_curl')
  // 第一次進站會跳背景表單，先按「稍後再填」（同 exercise.spec.ts 的 skipProfile）
  await page.getByRole('dialog').getByRole('button', { name: 'Later' }).click()

  const slot = page.getByTestId('preview-slot')
  const preview = slot.locator(READY)
  await expect(preview.locator('canvas')).toBeVisible()
  await expect(slot.getByTestId('preview-placeholder')).toHaveCount(0)
  await expect(preview).toHaveAttribute('data-mode', 'demo')
  // size="lg"：跟著外框高度（h-80，預設字級是 320px）走的正方形，在整列寬的外框裡置中
  // （代號沒接上時寬高是無效的 CSS：寬度撐滿外框，不是正方形）
  const sizes = async () => {
    const [box, frame] = [await preview.boundingBox(), await slot.boundingBox()]
    if (!box || !frame) throw new Error('量不到預覽位的大小')
    return { box, frame }
  }
  const { box, frame } = await sizes()
  expect(box.height).toBeCloseTo(frame.height, 0)
  expect(box.height).toBeCloseTo(320, 0)
  expect(box.width).toBeCloseTo(box.height, 0)
  expect(box.x - frame.x).toBeCloseTo(frame.x + frame.width - (box.x + box.width), 0)
  await nextFrames(page)
  await info.attach('exercise-page-demo.png', { body: await slot.screenshot(), contentType: 'image/png' })

  // 點「上臂晃動」：PreviewSlot 用 ruleId 傳 upper_arm_swing，3D 換成錯誤版
  await page.getByRole('button', { name: /Upper arm moves too much/ }).click()
  await expect(preview).toHaveAttribute('data-mode', 'error')
  await expect(preview).toHaveAttribute('data-rule-id', 'upper_arm_swing')
  await nextFrames(page)
  await info.attach('exercise-page-error.png', { body: await slot.screenshot(), contentType: 'image/png' })

  // 動作檔沒有 3D 錯誤版的規則（手肘外張）：播示範，畫面不壞
  await page.getByRole('button', { name: /Keep your elbows tucked in/ }).click()
  await expect(slot).toHaveAttribute('data-mode', 'error')
  await expect(preview).toHaveAttribute('data-mode', 'demo')
  await expect(preview.locator('canvas')).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-preview-engines', '1')

  // 320 寬的手機：外框比 320 窄，寬度收進外框，不會撐出去
  await page.setViewportSize({ width: 320, height: 640 })
  const narrow = await sizes()
  expect(narrow.frame.width).toBeLessThan(narrow.frame.height)
  expect(narrow.box.x).toBeGreaterThanOrEqual(narrow.frame.x - 0.5)
  expect(narrow.box.x + narrow.box.width).toBeLessThanOrEqual(narrow.frame.x + narrow.frame.width + 0.5)
  expect(pageErrors).toEqual([])
})
