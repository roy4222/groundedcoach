/// <reference lib="dom" />
// page.evaluate 裡的程式跑在瀏覽器，要 DOM 的型別。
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

  test('沒有動作檔的動作顯示「示範準備中」（ROY-785），不報錯', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.goto('/preview?move=no_such_move')
    const missing = page.locator('[data-testid="exercise-preview"][data-state="missing"]')
    await expect(missing).toHaveText('Demo coming soon')
    await page.evaluate(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
    await page.reload()
    await expect(missing).toHaveText('示範準備中')
    expect(errors).toEqual([])
  })

  test.describe('直向滑動', () => {
    test.use({ hasTouch: true, isMobile: true })

    /**
     * 等頁面停止捲動：scrollY 連續 15 個畫面沒變（最多等 3 秒）。
     * 滑完會有慣性捲動，機器忙時要好幾百毫秒才停；scrollTo(0, 0) 也擋不住還在進行的慣性。
     * 以前固定等 300 ms 就量、就歸零：第一次滑的慣性跑進第二次（touch-action:none）的量測，
     * 對照組偶爾捲了 6–117 px 而失敗（CI 上 4 個分支各紅過一次）。
     */
    async function settleScroll(page: Page): Promise<void> {
      await page.evaluate(
        () =>
          new Promise<void>((resolve) => {
            const start = performance.now()
            let last = Number.NaN
            let still = 0
            const tick = () => {
              still = window.scrollY === last ? still + 1 : 0
              last = window.scrollY
              if (still >= 15 || performance.now() - start > 3000) resolve()
              else requestAnimationFrame(tick)
            }
            requestAnimationFrame(tick)
          }),
      )
    }

    /**
     * 用 Chromium 的觸控事件（跟手指一樣經過 touch-action 判斷），從畫布中間往上滑 250 px，回傳這一次滑動讓頁面捲了多少。
     * 先等上一次的慣性停下、歸零、確定停在 0，滑完也等這一次的慣性停下才量。
     */
    async function swipeUpOnCanvas(page: Page): Promise<number> {
      await settleScroll(page)
      await page.evaluate(() => window.scrollTo(0, 0))
      await settleScroll(page)
      const before = await page.evaluate(() => window.scrollY)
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
      await settleScroll(page)
      return (await page.evaluate(() => window.scrollY)) - before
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
