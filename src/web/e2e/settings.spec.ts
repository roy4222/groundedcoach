import { expect, test } from '@playwright/test'

// 設定頁（mock）。ROY-763 精簡：看得到的是語言、你的背景（原本背景頁的 7 欄表單）、示範使用者；
// 資料來源、後端位址、示範碼、代號收在「展示用」收合裡，打開才看得到。

for (const { tag, viewport } of [
  { tag: '1440x900', viewport: { width: 1440, height: 900 } },
  { tag: '390x844', viewport: { width: 390, height: 844 } },
]) {
  test(`設定頁有語言、背景表單、示範使用者；資料來源只在「展示用」收合裡 ${tag}`, async ({ page }, info) => {
    // 假後端不查示範碼（health 回 auth: none）；這條要看示範碼欄位，所以把 health 改成要示範碼的後端
    await page.route('**/api/health', async (route) => {
      const res = await route.fetch()
      await route.fulfill({ response: res, json: { ...(await res.json()), auth: 'code' } })
    })
    await page.setViewportSize(viewport)
    await page.goto('/settings')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Settings')

    // 看得到的三塊
    await expect(page.getByRole('group', { name: 'Language' })).toBeVisible()
    const profile = page.getByRole('form', { name: 'Your background' })
    await expect(profile).toBeVisible()
    for (const name of [/Nickname/, 'Workouts per week', 'Height (cm)', 'Weight (kg)'])
      await expect(profile.getByRole('textbox', { name }).or(profile.getByRole('spinbutton', { name }))).toBeVisible()
    await expect(profile.getByRole('group', { name: 'Training level' })).toBeVisible()
    await expect(profile.getByRole('group', { name: /^Sex/ })).toBeVisible()
    await expect(profile.getByRole('group', { name: /^Injuries or pain/ })).toBeVisible()
    await expect(page.getByRole('group', { name: 'Demo users' })).toBeVisible()

    // 展示用的選項平常看不到
    const demo = page.getByTestId('settings-demo')
    await expect(demo).not.toHaveAttribute('open')
    await expect(page.getByRole('group', { name: 'Data source' })).toBeHidden()
    await expect(page.getByTestId('backend-url')).toBeHidden()
    await expect(page.getByTestId('backend-code')).toBeHidden()
    await expect(page.getByTestId('backend-test')).toBeHidden()
    await page.screenshot({ path: info.outputPath(`settings-${tag}.png`) })

    // 打開「展示用」：資料來源、真後端（網址、示範碼、測試連線）、代號都在裡面
    await page.getByText('For demos', { exact: true }).click()
    await expect(demo).toHaveAttribute('open')
    const sources = page.getByRole('group', { name: 'Data source' })
    await expect(sources).toBeVisible()
    await expect(sources.getByRole('radio')).not.toHaveCount(0)
    await expect(demo.getByTestId('backend-url')).toBeVisible()
    await expect(demo.getByTestId('backend-code')).toBeVisible()
    await expect(demo.getByTestId('backend-test')).toBeVisible()
    await expect(demo.getByTestId('user-id')).toHaveText(/^[a-z0-9_-]{3,64}$/)
    await demo.scrollIntoViewIfNeeded()
    await page.screenshot({ path: info.outputPath(`settings-demo-open-${tag}.png`) })
  })
}

test('設定頁切到 3 位示範使用者，同一頁的背景表單跟著換；切回「我自己」還原原本的代號', async ({ page }) => {
  await page.goto('/settings')
  const userId = page.getByTestId('user-id')
  const own = (await userId.textContent())!
  expect(own).toMatch(/^[a-z0-9_-]{3,64}$/)
  const demos = page.getByRole('group', { name: 'Demo users' })
  const profile = page.getByRole('form', { name: 'Your background' })

  const cases = [
    { label: /^Demo: beginner/, id: 'demo_novice', nickname: '小新', level: 'Beginner', shoulder: false },
    { label: /^Demo: shoulder injury/, id: 'demo_injured', nickname: '阿傑', level: 'Intermediate', shoulder: true },
    { label: /^Demo: advanced/, id: 'demo_advanced', nickname: 'Mia', level: 'Advanced', shoulder: false },
  ]
  for (const c of cases) {
    await demos.getByRole('radio', { name: c.label }).check()
    await expect(userId).toHaveText(c.id)
    await expect(page.getByText('This is a demo user.', { exact: false })).toBeVisible()
    await expect(profile.getByRole('textbox', { name: /Nickname/ })).toHaveValue(c.nickname)
    await expect(profile.getByRole('radio', { name: c.level })).toBeChecked()
    await expect(profile.getByRole('checkbox', { name: 'Shoulder' })).toBeChecked({ checked: c.shoulder })
  }

  await demos.getByRole('radio', { name: /^Me/ }).check()
  await expect(userId).toHaveText(own)
  await expect(page.getByText('This is a demo user.', { exact: false })).toBeHidden()
  await page.reload()
  await expect(userId).toHaveText(own)
})

test('在設定頁存背景：存好提示、重新整理後還在（mock 記在瀏覽器）', async ({ page }) => {
  await page.goto('/settings')
  const profile = page.getByRole('form', { name: 'Your background' })
  await profile.getByRole('textbox', { name: /Nickname/ }).fill('Kai')
  await profile.getByRole('radio', { name: 'Intermediate' }).check()
  await profile.getByRole('button', { name: 'Save' }).click()
  await expect(profile.getByText('Saved.')).toBeVisible()
  await page.reload()
  await expect(profile.getByRole('textbox', { name: /Nickname/ })).toHaveValue('Kai')
  await expect(profile.getByRole('radio', { name: 'Intermediate' })).toBeChecked()
})

test('中文：區塊標題與「展示用」', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  await page.goto('/settings')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('設定')
  await expect(page.getByRole('group', { name: '介面語言' })).toBeVisible()
  await expect(page.getByRole('form', { name: '你的背景' })).toBeVisible()
  await expect(page.getByRole('group', { name: '示範使用者' })).toBeVisible()
  await expect(page.getByRole('group', { name: '資料來源' })).toBeHidden()
  await page.getByText('展示用', { exact: true }).click()
  await expect(page.getByRole('group', { name: '資料來源' })).toBeVisible()
  await expect(page.getByRole('group', { name: '真後端' })).toBeVisible()
})

test('公開站（mock 後端、不覆寫 health）：打開「展示用」看不到示範碼欄位（ROY-784）', async ({ page }) => {
  // 假後端不查示範碼（contracts/mock/handler.ts），health 照實回 auth: none
  await page.goto('/settings')
  await page.getByText('For demos', { exact: true }).click()
  const demo = page.getByTestId('settings-demo')
  await expect(demo.getByTestId('backend-url')).toBeVisible()
  await expect(demo.getByTestId('backend-no-code')).toBeVisible()
  await expect(demo.getByTestId('backend-code')).toBeHidden()
  await demo.getByTestId('backend-test').click()
  await expect(demo.getByTestId('backend-result')).toHaveAttribute('data-guard', 'none')
})

test('真後端開了不查示範碼的開關（health 回 auth: none）時，設定頁藏起示範碼欄位（ROY-784）', async ({ page }) => {
  // 模擬真後端設了 GC_API_NO_CODE=1：明確覆寫 health，不靠 mock 範例檔現在剛好回 none（上一條「公開站」測的是 mock 本身）
  await page.route('**/api/health', async (route) => {
    const res = await route.fetch()
    await route.fulfill({ response: res, json: { ...(await res.json()), auth: 'none' } })
  })
  await page.goto('/settings')
  await page.getByText('For demos', { exact: true }).click()
  const demo = page.getByTestId('settings-demo')
  await expect(demo.getByTestId('backend-url')).toBeVisible()
  await expect(demo.getByTestId('backend-no-code')).toBeVisible()
  await expect(demo.getByTestId('backend-code')).toBeHidden()
  await demo.getByTestId('backend-test').click()
  await expect(demo.getByTestId('backend-result')).toHaveAttribute('data-guard', 'none')
})

test('舊後端（health 沒有 auth）或 health 回 503：示範碼欄位照常顯示（ROY-784）', async ({ page }) => {
  let mode: 'old' | 'down' = 'old'
  await page.route('**/api/health', async (route) => {
    if (mode === 'down') return route.fulfill({ status: 503, body: 'down' })
    const res = await route.fetch()
    const { auth: _drop, ...old } = await res.json()
    await route.fulfill({ response: res, json: old })
  })
  for (const m of ['old', 'down'] as const) {
    mode = m
    const health = page.waitForResponse('**/api/health')
    await page.goto('/settings')
    await health
    await page.getByText('For demos', { exact: true }).click()
    const demo = page.getByTestId('settings-demo')
    await expect(demo.getByTestId('backend-code')).toBeVisible()
    await expect(demo.getByTestId('backend-no-code')).toBeHidden()
  }
})

test('從不查示範碼的後端換到別的網址：新的 health 回來前不留「不用示範碼」（ROY-784）', async ({ page }) => {
  await page.route('**/api/health', async (route) => {
    const res = await route.fetch()
    await route.fulfill({ response: res, json: { ...(await res.json()), auth: 'none' } })
  })
  await page.route('https://slow.example.test/api/health', () => {}) // 永遠不回
  await page.goto('/settings')
  await page.getByText('For demos', { exact: true }).click()
  const demo = page.getByTestId('settings-demo')
  await expect(demo.getByTestId('backend-no-code')).toBeVisible()
  await demo.getByTestId('backend-url').fill('https://slow.example.test')
  await expect(demo.getByTestId('backend-no-code')).toBeHidden({ timeout: 1000 })
  await expect(demo.getByTestId('backend-code')).toBeVisible()
})
