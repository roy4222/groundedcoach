import { expect, test } from '@playwright/test'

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
      // 首頁第一次進站會跳背景表單（ROY-631），先按「稍後再填」
      await page.getByRole('dialog').getByRole('button', { name: 'Later' }).click()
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
      await expect(navZh.getByRole('link', { name: '首頁' })).toBeVisible()
      await expect(navZh.getByRole('link', { name: '設定' })).toBeVisible()
      await expect(badge).toContainText('假資料')
      await expect(page.getByText('有出處的 AI 動作教練')).toBeVisible()
      await expect(page.getByRole('group', { name: '介面語言' })).toBeVisible()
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
      await expect(page.getByRole('radio', { name: /^真後端/ })).toBeChecked()
      await page.screenshot({ path: testInfo.outputPath(`settings-${viewport.width}.png`), fullPage: true })

      // 切回英文、回首頁：首頁標題也跟著換，模式仍是 live
      await page.getByRole('radio', { name: 'English' }).check()
      await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Home' }).click()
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
