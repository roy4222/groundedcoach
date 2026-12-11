import { expect, test } from '@playwright/test'

// 骨架的冒煙測試：只看外部行為，不綁畫面內容（畫面由之後的票換掉）。

test('首頁開得起來', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('#root')).not.toBeEmpty()
})

test('瀏覽器直接開 /api/ 也先進 Worker、回 JSON（不是 SPA 的 HTML）', async ({ page }) => {
  // /api/* 由 Worker 交給合約 mock（ROY-650）：health 回 200，不存在的端點回 404 的 JSON 錯誤，兩者都不是 SPA。
  const res = await page.goto('/api/health')
  expect(res?.status()).toBe(200)
  expect(res?.headers()['content-type']).toContain('application/json')
  expect(await res?.json()).toMatchObject({ status: 'ok' })
  const missing = await page.goto('/api/')
  expect(missing?.status()).toBe(404)
  expect(missing?.headers()['content-type']).toContain('application/json')
  expect(await missing?.json()).toMatchObject({ error: { code: 'not_found' } })
})

test('找不到的頁面回 SPA', async ({ page }) => {
  const res = await page.goto('/no-such-page')
  expect(res?.status()).toBe(200)
  await expect(page.locator('#root')).not.toBeEmpty()
})
