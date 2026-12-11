import { expect, test } from '@playwright/test'

// 骨架的冒煙測試：只看外部行為，不綁畫面內容（畫面由之後的票換掉）。

test('首頁開得起來', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('#root')).not.toBeEmpty()
})

test('瀏覽器直接開 /api/ 也先進 Worker、回 JSON（不是 SPA 的 HTML）', async ({ page }) => {
  const res = await page.goto('/api/')
  expect(res?.status()).toBe(200)
  expect(res?.headers()['content-type']).toContain('application/json')
  expect(await res?.json()).toBeInstanceOf(Object)
})

test('找不到的頁面回 SPA', async ({ page }) => {
  const res = await page.goto('/no-such-page')
  expect(res?.status()).toBe(200)
  await expect(page.locator('#root')).not.toBeEmpty()
})
