import { expect, test } from '@playwright/test'
import { serveBackendCatalog } from './exercises.shared.ts'

// ROY-765：舊的動作說明頁 /exercise/:id 併進動作庫，網址轉到 /exercises#id（Spec「頁面與路由」）。
// 先紅後綠：拿掉 features/exercise/route.tsx（轉址）時，舊網址沒有頁，外殼把它丟回首頁，這幾條都會紅。

for (const id of ['bicep_curl', 'lateral_raise', 'squat']) {
  test(`舊網址 /exercise/${id} 轉到 /exercises#${id}，捲到那張卡`, async ({ page }) => {
    await serveBackendCatalog(page)
    const visited: string[] = []
    page.on('framenavigated', (f) => f === page.mainFrame() && visited.push(new URL(f.url()).pathname))
    await page.goto(`/exercise/${id}`)
    await expect(page).toHaveURL(new RegExp(`/exercises#${id}$`))
    const card = page.locator(`article[data-exercise="${id}"]`)
    await expect(card).toHaveAttribute('data-selected', 'true')
    await expect(card).toBeInViewport()
    expect(visited, '沒有先被丟回首頁').not.toContain('/')
  })
}

test('沒有的動作：照樣轉到動作庫，不壞、不選任何卡', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/exercise/no_such_exercise')
  await expect(page).toHaveURL(/\/exercises#no_such_exercise$/)
  await expect(page.locator('article[data-exercise]').first()).toBeVisible()
  await expect(page.locator('article[data-selected="true"]')).toHaveCount(0)
  expect(errors).toEqual([])
})
