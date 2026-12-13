import { expect, test, type Page } from '@playwright/test'
import { makeData, mockApi, openAnalysis, videoReady } from './analysis.fixtures.ts'
import { ensureAssets } from './assets/make.ts'

/**
 * dev server 熱更新的錯誤不算這頁的錯：別的 spec 會暫時寫入 src/ 底下的檔（例如 3D 預覽位的假元件），
 * vite 重新載入（網址帶 ?t=）或 /@vite/client 報的錯只在 dev 出現，正式 build 不會有。
 */
const fromHotReload = (url: string) => url.includes('/@vite/client') || /[?&]t=\d+/.test(url)

// 組間休息倒數（mock）。秒數來自 mock 的動作目錄與使用者背景（隨機 userId → 預設新手）。
// 真手機的鎖屏、Wake Lock 實況看 X17；這裡只證明桌機 Chromium 的行為。

test.use({
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
  permissions: ['camera'],
})

/** 目錄裡彎舉的新手秒數（從 mock 的 /api/exercises 讀，不寫死）。 */
async function curlBeginnerRest(page: Page): Promise<number> {
  const res = await page.request.get('/api/exercises')
  const catalog = (await res.json()) as { exercises: { id: string; rest_sec_by_level: Record<string, number> | null }[] }
  return catalog.exercises.find((e) => e.id === 'bicep_curl')!.rest_sec_by_level!.beginner!
}

function watchErrors(page: Page) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && !fromHotReload(m.location().url) && errors.push(m.text()))
  return errors
}

/** 頁面上不能有任何要打字的地方（健身時手上有啞鈴）。 */
async function expectNoTyping(page: Page) {
  await expect(page.locator('input, textarea, select, [contenteditable="true"], [contenteditable=""]')).toHaveCount(0)
}

/** 直接發 set_end（用 app 的同一個事件模組）；背景、Wake Lock 的測試不用真的錄。 */
async function emitSetEnd(page: Page) {
  await page.evaluate(async () => {
    const url = '/src/lib/events.ts'
    const events = await import(/* @vite-ignore */ url)
    events.emit('set_end', { exercise: 'bicep_curl', reps: 8 })
  })
}

/** 模擬切到背景／回前景（改 document.visibilityState 並發 visibilitychange）。 */
async function setVisible(page: Page, visible: boolean) {
  await page.evaluate((v) => {
    const doc = (globalThis as unknown as Record<string, any>).document
    Object.defineProperty(doc, 'visibilityState', { configurable: true, get: () => (v ? 'visible' : 'hidden') })
    Object.defineProperty(doc, 'hidden', { configurable: true, get: () => !v })
    doc.dispatchEvent(new (globalThis as unknown as Record<string, any>).Event('visibilitychange'))
  }, visible)
}

const remaining = (page: Page) => page.getByTestId('rest-remaining')

/**
 * 直接發 set_end 的測試開這頁：休息倒數是全域浮層，哪一頁都會出現。
 * 不開首頁，因為第一次進站時首頁會跳出背景表單（對話框蓋住整頁，role 查不到底下的元素）；
 * 錄影頁不帶動作時，不開相機、也不跳表單。
 */
const NO_DIALOG_PAGE = '/capture'

test('頁面內錄影停止後倒數自動出現（從建議秒數開始），全程沒有輸入框；可加減 15 秒', async ({ page }, testInfo) => {
  const errors = watchErrors(page)
  const restSec = await curlBeginnerRest(page)
  await page.goto('/capture?exercise=bicep_curl')
  await expectNoTyping(page)
  await expect(page.getByRole('button', { name: 'Record' })).toBeEnabled()
  await expect(page.getByTestId('rest-timer')).toHaveCount(0)

  await page.getByRole('button', { name: 'Record' }).click()
  await expect(page.getByTestId('recording')).toBeVisible({ timeout: 5000 })
  await expectNoTyping(page)
  await page.waitForTimeout(1000)
  await page.getByRole('button', { name: 'Stop' }).click()

  // 不按任何按鈕，倒數自己出現
  const timer = page.getByTestId('rest-timer')
  await expect(timer).toHaveAttribute('data-phase', 'running')
  const shown = Number(await remaining(page).getAttribute('data-sec'))
  expect(shown).toBeLessThanOrEqual(restSec)
  expect(shown).toBeGreaterThanOrEqual(restSec - 3)
  await expect(page.getByTestId('take-preview')).toBeVisible()
  await expectNoTyping(page)
  await page.screenshot({ path: testInfo.outputPath('rest-after-capture.png') })

  // 加減 15 秒
  const before = Number(await remaining(page).getAttribute('data-sec'))
  await page.getByRole('button', { name: 'Rest 15 seconds more' }).click()
  const plus = Number(await remaining(page).getAttribute('data-sec'))
  expect(plus - before).toBeGreaterThanOrEqual(14)
  expect(plus - before).toBeLessThanOrEqual(15)
  await page.getByRole('button', { name: 'Rest 15 seconds less' }).click()
  await page.getByRole('button', { name: 'Rest 15 seconds less' }).click()
  const minus = Number(await remaining(page).getAttribute('data-sec'))
  expect(plus - minus).toBeGreaterThanOrEqual(30)
  expect(plus - minus).toBeLessThanOrEqual(31)
  await expectNoTyping(page)
  expect(errors).toEqual([])
})

test('Wake Lock 被拒：倒數照常、不報錯', async ({ page }) => {
  await page.addInitScript(() => {
    const w = globalThis as unknown as Record<string, any>
    w.__wakeLockRequests = 0
    Object.defineProperty(w.navigator, 'wakeLock', {
      configurable: true,
      value: {
        request: () => {
          w.__wakeLockRequests += 1
          return Promise.reject(new w.DOMException('Wake Lock permission request denied', 'NotAllowedError'))
        },
      },
    })
  })
  const errors = watchErrors(page)
  await page.goto(NO_DIALOG_PAGE)
  await emitSetEnd(page)
  await expect(page.getByTestId('rest-timer')).toHaveAttribute('data-phase', 'running')
  const first = Number(await remaining(page).getAttribute('data-sec'))
  await expect.poll(async () => Number(await remaining(page).getAttribute('data-sec')), { timeout: 5000 }).toBeLessThan(first)
  expect(await page.evaluate(() => (globalThis as unknown as Record<string, any>).__wakeLockRequests)).toBeGreaterThan(0)
  await expect(page.getByTestId('rest-timer')).toBeVisible()
  expect(errors).toEqual([])
})

test('切到背景再回來：剩餘秒數照時間差算，不是暫停；歸零有提示', async ({ page }, testInfo) => {
  const errors = watchErrors(page)
  const restSec = await curlBeginnerRest(page)
  const t0 = new Date('2026-12-18T10:00:00Z').getTime()
  await page.clock.install({ time: t0 })
  // 裝好就停住（ROY-767）：之後的時間只照測試推，跟頁面載入多久無關。
  // 停在 t0＋1 秒：pauseAt 只能往後跳，停在 t0 會因為已經過了幾毫秒而丟錯。
  await page.clock.pauseAt(t0 + 1000)
  await page.goto(NO_DIALOG_PAGE)
  await emitSetEnd(page)
  await expect(page.getByTestId('rest-timer')).toHaveAttribute('data-phase', 'running')
  await expect(remaining(page)).toHaveAttribute('data-sec', String(restSec))

  // 切到背景；背景 30 秒內計時器一次都不跑（手機鎖屏時 JS 被暫停）
  const before = Number(await remaining(page).getAttribute('data-sec'))
  await setVisible(page, false)
  await page.clock.setSystemTime(t0 + 31_000)
  await setVisible(page, true)
  await page.clock.runFor(300)
  await expect(remaining(page)).toHaveAttribute('data-sec', String(before - 30))
  await page.screenshot({ path: testInfo.outputPath('rest-running.png') })

  // 時間走完：歸零提示
  await page.clock.runFor((before - 30) * 1000 + 500)
  await expect(page.getByTestId('rest-timer')).toHaveAttribute('data-phase', 'done')
  await expect(page.getByRole('alert')).toHaveText('Rest is over — start your next set')
  await page.screenshot({ path: testInfo.outputPath('rest-done.png') })
  await page.getByRole('button', { name: 'Close rest timer' }).click()
  await expect(page.getByTestId('rest-timer')).toHaveCount(0)
  await expectNoTyping(page)
  expect(errors).toEqual([])
})

/**
 * 「開始休息」不蓋住頁面上可點的東西：
 * 1. 它在自己的一整條裡（左右兩端也是那一條），不是浮在內容上面，所以內容不會從它旁邊露出來又被它擋住；
 * 2. 每個可點的元素捲到畫面中間時，中心點不是休息那條；
 * 3. 捲到底時，沒有任何可點的元素和休息那條重疊（頁面底部有留出它的高度）。
 * 回傳被蓋住的地方（空陣列＝都沒蓋到）。
 */
async function coveredByRest(page: Page): Promise<string[]> {
  return page.evaluate(async () => {
    const REST = '[data-testid="rest-dock"], [data-testid="rest-start"]'
    const frame = () => new Promise<void>((done) => requestAnimationFrame(() => done()))
    const name = (el: Element) => (el.getAttribute('aria-label') || el.textContent || el.tagName).trim().slice(0, 40)
    const items = [...document.querySelectorAll('main :is(button, a[href], input, select, textarea, [role="slider"])')].filter(
      (el) => {
        const r = el.getBoundingClientRect()
        return r.width > 1 && r.height > 1
      },
    )
    const out: string[] = []
    const bar = document.querySelector(REST)!.getBoundingClientRect()
    // 內容區的左緣：寬螢幕時左邊是導覽（ROY-755），導覽不算內容
    const left = parseFloat(getComputedStyle(document.querySelector('main')!.parentElement!).paddingLeft)
    for (const x of [left + 2, window.innerWidth - 2])
      if (!document.elementFromPoint(x, bar.y + bar.height / 2)?.closest(REST)) out.push(`floats over content at x=${x}`)
    for (const el of items) {
      el.scrollIntoView({ block: 'center' })
      await frame()
      const r = el.getBoundingClientRect()
      if (document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)?.closest(REST)) out.push(`center: ${name(el)}`)
    }
    window.scrollTo(0, document.documentElement.scrollHeight)
    await frame()
    const rest = document.querySelector(REST)!.getBoundingClientRect()
    for (const el of items) {
      const r = el.getBoundingClientRect()
      if (r.bottom > rest.top && r.top < rest.bottom && r.right > rest.left && r.left < rest.right) out.push(`bottom: ${name(el)}`)
    }
    return out
  })
}

for (const viewport of [
  { width: 390, height: 844 },
  { width: 1280, height: 800 },
]) {
  const tag = `${viewport.width}x${viewport.height}`
  test.describe(`「開始休息」不蓋住可點的內容 ${tag}`, () => {
    test.use({ viewport })

    test('上傳頁：捲到底看得到整個「同意」勾選框，點得到；開始倒數後面板也不蓋住它', async ({ page, browser }, testInfo) => {
      const assets = await ensureAssets(browser)
      // 還沒同意、選了檔：頁面最長（同意說明＋「要先勾同意」），同意勾選框是最下面一個可點的
      await page.goto('/upload/bicep_curl')
      await page.locator('input[type=file]').setInputFiles(assets.ok)
      await expect(page.getByTestId('problems')).toBeVisible()
      await expect(page.getByTestId('rest-start')).toBeVisible()
      expect(await coveredByRest(page)).toEqual([])
      const last = page.getByRole('checkbox')
      const box = (await last.boundingBox())!
      expect(box.y + box.height).toBeLessThanOrEqual((await page.getByTestId('rest-start').boundingBox())!.y)
      await page.screenshot({ path: testInfo.outputPath(`rest-start-upload-${tag}.png`) })
      // 真的點得到（被蓋住時 Playwright 會說別的元素接走了點擊）
      await last.click({ trial: true, timeout: 2000 })

      // 按「開始休息」：倒數面板浮在導覽列上方，捲到底時上傳鈕仍在它上方
      await page.getByTestId('rest-start').click()
      const panel = page.getByTestId('rest-timer')
      await expect(panel).toHaveAttribute('data-phase', 'running')
      await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))
      await expect
        .poll(async () => {
          const b = (await last.boundingBox())!
          return b.y + b.height - (await panel.boundingBox())!.y
        })
        .toBeLessThanOrEqual(0)
      await page.screenshot({ path: testInfo.outputPath(`rest-running-upload-${tag}.png`) })
      await last.click({ trial: true, timeout: 2000 })
    })

    test('報告頁：每下的按鈕、圖、影片控制列、建議裡的連結都不被蓋住；捲到底也一樣', async ({ page }, testInfo) => {
      await mockApi(page, makeData(), { video: true })
      await openAnalysis(page)
      await videoReady(page)
      // 檢查清單、AI 教練改收在「進階」裡（ROY-762、ROY-782），等最上面的總結出來
      await expect(page.getByTestId('summary')).toBeVisible()
      await expect(page.getByTestId('rest-start')).toBeVisible()
      await page.screenshot({ path: testInfo.outputPath(`rest-start-report-top-${tag}.png`) })
      expect(await coveredByRest(page)).toEqual([])
      await page.screenshot({ path: testInfo.outputPath(`rest-start-report-bottom-${tag}.png`) })
      // 休息鈕本身照樣能按、按了開始倒數
      await page.getByTestId('rest-start').click()
      await expect(page.getByTestId('rest-timer')).toHaveAttribute('data-phase', 'running')
    })
  })
}

test('上傳頁的動作在路徑上（/upload/<動作>，ROY-769）：手動開始休息照那個動作的秒數', async ({ page }) => {
  // 把彎舉新手的秒數改成 45：和讀不到動作時的備用秒數（90）分得開
  await page.route('**/api/exercises', async (route) => {
    const response = await route.fetch()
    const json = (await response.json()) as { exercises: { id: string; rest_sec_by_level: Record<string, number> | null }[] }
    json.exercises.find((e) => e.id === 'bicep_curl')!.rest_sec_by_level!.beginner = 45
    await route.fulfill({ response, json })
  })
  await page.goto('/upload/bicep_curl')
  await page.getByTestId('rest-start').click()
  await expect(page.getByTestId('rest-timer')).toHaveAttribute('data-phase', 'running')
  const sec = Number(await remaining(page).getAttribute('data-sec'))
  expect(sec, '照彎舉的 45 秒，不是備用的 90 秒').toBeGreaterThan(40)
  expect(sec).toBeLessThanOrEqual(45)
  // 上傳頁自己也讀動作目錄（名稱、小人，ROY-763）：測試結束時可能還在路上，收掉攔截免得報「Test ended」
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})
