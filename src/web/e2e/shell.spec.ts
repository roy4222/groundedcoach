import { expect, test, type Page } from '@playwright/test'

// 導覽 8 項（ROY-755；ROY-783 加「我的資料」；ROY-796 加「AI 流程紀錄」）：照 Spec 的順序；即時、動作還沒有頁（T4、T6a 註冊），點了會被導回首頁。
const NAV = [
  { name: 'Overview', path: '/' },
  { name: 'Live', path: '/live' },
  { name: 'Upload', path: '/upload' },
  { name: 'History', path: '/history' },
  { name: 'Exercises', path: '/exercises' },
  { name: 'Profile', path: '/profile' },
  { name: 'AI log', path: '/agent-log' },
  { name: 'Settings', path: '/settings' },
]
const REGISTERED = new Set(['/', '/upload', '/history', '/profile', '/agent-log', '/settings'])
// 窄於 360 px 底部放不下第 8 項（每項至少 44 px）：AI 流程紀錄改放頁首（agent-log-home.spec.ts）
const NAV_NARROW = NAV.filter((n) => n.name !== 'AI log')

/** 記下主框架的每次網址變化（含 pushState）：還沒註冊的頁會馬上被導回首頁，只看有沒有轉到那個網址。 */
function trackPaths(page: Page): string[] {
  const paths: string[] = []
  page.on('framenavigated', (f) => {
    if (f === page.mainFrame()) paths.push(new URL(f.url()).pathname)
  })
  return paths
}

test.describe('導覽 1440×900', () => {
  test.use({ viewport: { width: 1440, height: 900 } })

  test('左側 68 px 細導覽 8 項依序、設定在最下面；點了到對的路徑；頁面底色是 --gc-page', async ({ page }, testInfo) => {
    const paths = trackPaths(page)
    await page.goto('/settings')
    const nav = page.getByRole('navigation', { name: 'Main' })
    const links = nav.getByRole('link')
    await expect(links).toHaveText(NAV.map((n) => n.name))
    await expect(nav.locator('a svg')).toHaveCount(NAV.length)
    const box = (await nav.boundingBox())!
    expect(box).toMatchObject({ x: 0, y: 0, width: 68, height: 900 })
    const settings = (await links.last().boundingBox())!
    expect(settings.y + settings.height, '設定在最下面').toBeGreaterThan(900 - 80)
    await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(20, 23, 36)')
    await page.screenshot({ path: testInfo.outputPath('nav-1440.png') })

    for (const { name, path } of NAV) {
      const before = paths.length
      await links.filter({ hasText: name }).click()
      await expect.poll(() => paths.slice(before), `點「${name}」要轉到 ${path}`).toContain(path)
      if (REGISTERED.has(path)) await expect(page).toHaveURL(new RegExp(`${path === '/' ? '' : path}/?$`))
    }
  })
})

test('390 寬：導覽是底部一排 8 個圖示', async ({ page }) => {
  await page.goto('/')
  const nav = page.getByRole('navigation', { name: 'Main' })
  const links = nav.getByRole('link')
  await expect(links).toHaveText(NAV.map((n) => n.name))
  await expect(nav.locator('a svg')).toHaveCount(NAV.length)
  const box = (await nav.boundingBox())!
  expect(box.width).toBe(390)
  expect(Math.round(box.y + box.height)).toBe(844)
  const tops = await links.evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)))
  expect(new Set(tops).size, '8 項在同一排').toBe(1)
})

test('320 寬（英文字最長）：底部 7 項都在畫面裡，最後一項（設定）不被擠出去', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 })
  await page.goto('/')
  const links = page.getByRole('navigation', { name: 'Main' }).getByRole('link')
  await expect(links).toHaveText(NAV_NARROW.map((n) => n.name)) // 字只是藏起來給螢幕報讀，連結名稱照舊
  const boxes = await links.evaluateAll((els) => els.map((e) => e.getBoundingClientRect()).map((r) => ({ left: r.left, right: r.right, width: r.width })))
  expect(boxes.at(-1)!.right, '設定的右邊在畫面裡').toBeLessThanOrEqual(320)
  expect(Math.min(...boxes.map((b) => b.left))).toBeGreaterThanOrEqual(0)
  for (const b of boxes) expect(b.width, '每一項至少 44 px 好點').toBeGreaterThanOrEqual(44)
  expect(await page.evaluate(() => document.documentElement.scrollWidth), '整頁不橫向捲').toBeLessThanOrEqual(320)
})

test('導覽列的「我的資料」進 /profile（ROY-783）；中文叫「我的資料」', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Profile' }).click()
  await expect(page).toHaveURL(/\/profile$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Your background')
  await page.evaluate(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  await page.reload()
  const link = page.getByRole('navigation', { name: '主選單' }).getByRole('link', { name: '我的資料' })
  await expect(link).toHaveAttribute('href', '/profile')
  await expect(link).toHaveAttribute('aria-current', 'page')
})

test('第一次進站不跳背景表單', async ({ page }) => {
  await page.goto('/')
  // 舊版是讀到背景（is_default）才跳：等網路靜下來再看
  await page.waitForLoadState('networkidle')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
})

// 外殼：手機（390×844）與桌機（1280×800）各跑一次。截圖存在 test-results/ 底下（PR 附圖用）。
const SIZES = [
  { width: 390, height: 844 },
  { width: 1280, height: 800 },
]

for (const viewport of SIZES) {
  test.describe(`外殼 ${viewport.width}×${viewport.height}`, () => {
    test.use({ viewport })

    test('首頁 → 設定頁；切語言整頁跟著換；切模式重新整理後仍保留', async ({ page }, testInfo) => {
      const errors: string[] = []
      page.on('pageerror', (e) => errors.push(e.message))
      page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))

      const h1 = page.getByRole('heading', { level: 1 })
      const badge = page.getByTestId('mode-badge')

      // 首頁：英文、預設 mock，頁首看得到目前模式；三種狀態標籤都有圖示＋文字
      await page.goto('/')
      await expect(h1).toHaveText('Train with feedback you can check')
      await expect(badge).toBeVisible()
      await expect(badge).toHaveAttribute('data-mode', 'mock')
      await expect(badge).toContainText('Mock')
      await expect(page.locator('[data-status]')).toHaveText(['Looks good', 'Needs fixing', "Can't tell"])
      await expect(page.locator('[data-status] svg')).toHaveCount(3)
      await page.screenshot({ path: testInfo.outputPath(`home-${viewport.width}.png`), fullPage: true })

      // 進設定頁
      await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Settings' }).click()
      await expect(page).toHaveURL(/\/settings$/)
      await expect(h1).toHaveText('Settings')
      await expect(page.getByTestId('user-id')).toHaveText(/^[a-z0-9_-]{3,64}$/)

      // 切中文：標題、導覽、模式標籤、頁首副標、區塊標題、<html lang> 一起換
      await page.getByRole('radio', { name: '中文' }).check()
      await expect(h1).toHaveText('設定')
      const navZh = page.getByRole('navigation', { name: '主選單' })
      await expect(navZh.getByRole('link', { name: '總覽' })).toBeVisible()
      await expect(navZh.getByRole('link', { name: '設定' })).toBeVisible()
      await expect(badge).toContainText('假資料')
      await expect(page.getByText('有出處的 AI 動作教練')).toBeVisible()
      await expect(page.getByRole('group', { name: '介面語言' })).toBeVisible()
      // 資料來源收在「展示用」收合裡（ROY-763）
      await expect(page.getByRole('group', { name: '資料來源' })).toBeHidden()
      await page.getByText('展示用', { exact: true }).click()
      await expect(page.getByRole('group', { name: '資料來源' })).toBeVisible()
      await expect(page.locator('html')).toHaveAttribute('lang', 'zh-Hant')

      // 切真後端：頁首馬上變；重新整理後語言、模式都還在
      await page.getByRole('radio', { name: /^真後端/ }).check()
      await expect(badge).toHaveAttribute('data-mode', 'live')
      await expect(badge).toContainText('真後端')
      await page.reload()
      await expect(h1).toHaveText('設定')
      await expect(badge).toHaveAttribute('data-mode', 'live')
      await expect(badge).toContainText('真後端')
      await page.getByText('展示用', { exact: true }).click()
      await expect(page.getByRole('radio', { name: /^真後端/ })).toBeChecked()
      await page.screenshot({ path: testInfo.outputPath(`settings-${viewport.width}.png`), fullPage: true })

      // 切回英文、回首頁：首頁標題也跟著換，模式仍是 live
      await page.getByRole('radio', { name: 'English' }).check()
      await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Overview' }).click()
      await expect(h1).toHaveText('Train with feedback you can check')
      await expect(badge).toContainText('Live')

      expect(errors).toEqual([])
    })
  })
}

test('userId 第一次開站產生，重新整理後不變', async ({ page }) => {
  await page.goto('/settings')
  const id = await page.getByTestId('user-id').textContent()
  expect(id).toMatch(/^[a-z0-9_-]{3,64}$/)
  await page.reload()
  await expect(page.getByTestId('user-id')).toHaveText(id!)
})

test('不存在的頁面回首頁', async ({ page }) => {
  await page.goto('/no-such-page')
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByTestId('mode-badge')).toBeVisible()
})
