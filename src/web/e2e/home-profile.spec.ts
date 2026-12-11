import { expect, test, type Page, type Request } from '@playwright/test'

// 首頁＋背景表單（mock：同源 Worker 回合約範例檔）。截圖存在 test-results/ 底下（PR 附圖用）。
const SIZES = [
  { width: 390, height: 844 },
  { width: 1280, height: 800 },
]

const PROFILE_PUT = /\/api\/users\/[^/]+\/profile$/

/** 記下送出的每個 PUT 背景請求（守門要斷言「沒送出」）。 */
function trackPuts(page: Page): Request[] {
  const puts: Request[] = []
  page.on('request', (r) => {
    if (r.method() === 'PUT' && PROFILE_PUT.test(new URL(r.url()).pathname)) puts.push(r)
  })
  return puts
}

function noErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  return errors
}

for (const viewport of SIZES) {
  test.describe(`首頁與背景 ${viewport.width}×${viewport.height}`, () => {
    test.use({ viewport })

    test('第一次進站跳表單；身高 30、體重 -5 被擋且不送 PUT；合理的值送出，重新整理後還在', async ({ page }, testInfo) => {
      const errors = noErrors(page)
      const puts = trackPuts(page)
      const shot = (name: string) => page.screenshot({ path: testInfo.outputPath(`${name}-${viewport.width}.png`), fullPage: true })

      await page.goto('/')
      const dialog = page.getByRole('dialog', { name: 'Tell us a little about you' })
      await expect(dialog).toBeVisible()
      await expect(dialog.getByTestId('profile-why')).toHaveText(
        'Your background only changes how many points a report lists, its tone, and your rest time. It never changes how your form is judged.',
      )
      await shot('first-visit')

      // 守門（先紅後綠的紅）：不合理的值 → 逐欄顯示原因，不送 PUT
      const height = dialog.getByRole('spinbutton', { name: 'Height (cm)' })
      const weight = dialog.getByRole('spinbutton', { name: 'Weight (kg)' })
      await height.fill('30')
      await weight.fill('-5')
      await dialog.getByRole('button', { name: 'Save' }).click()
      await expect(dialog.getByRole('status')).toHaveText('Not saved. Fix the fields marked below.')
      // 門檻全取自合約 C1c（身高 ≥50、體重 >0；PM 12/11），前端不另訂
      await expect(dialog.locator('[data-error-for="height_cm"]')).toHaveText('Must be at least 50.')
      await expect(dialog.locator('[data-error-for="weight_kg"]')).toHaveText('Must be more than 0.')
      await expect(height).toHaveAttribute('aria-invalid', 'true')
      await expect(weight).toHaveAttribute('aria-invalid', 'true')
      // 不經按鈕：在欄位裡按 Enter 送出表單，一樣擋
      await weight.press('Enter')
      await expect(dialog.getByRole('status')).toHaveText('Not saved. Fix the fields marked below.')
      expect(puts).toHaveLength(0)
      await shot('blocked')

      // 瀏覽器認不得的數字（`1e`，輸入框的 value 是空字串）：不會悄悄存成「不填」，一樣交給合約擋
      await weight.fill('')
      await weight.pressSequentially('1e')
      await expect(weight).not.toHaveAttribute('aria-invalid', 'true') // 改過的欄位先收掉舊原因
      await dialog.getByRole('button', { name: 'Save' }).click()
      await expect(dialog.locator('[data-error-for="weight_kg"]')).toHaveText('Enter a number.')
      expect(puts).toHaveLength(0)

      // 綠：合理的值 → 送出一次 PUT，body 就是合約的 ProfileUpdate（mock 照合約驗，不合回 400）
      await dialog.getByRole('textbox', { name: /Nickname/ }).fill('Alex')
      await dialog.getByRole('radio', { name: 'Intermediate' }).check()
      await dialog.getByRole('spinbutton', { name: 'Workouts per week' }).fill('3')
      await height.fill('172')
      await expect(height).not.toHaveAttribute('aria-invalid', 'true')
      await weight.fill('68.5')
      await dialog.getByRole('checkbox', { name: 'Shoulder' }).check()
      await dialog.getByRole('textbox', { name: 'Details: Shoulder' }).fill('old strain')
      const [put] = await Promise.all([
        page.waitForResponse((r) => r.request().method() === 'PUT' && PROFILE_PUT.test(new URL(r.url()).pathname)),
        dialog.getByRole('button', { name: 'Save' }).click(),
      ])
      expect(put.status()).toBe(200)
      expect(put.request().postDataJSON()).toEqual({
        nickname: 'Alex',
        level: 'intermediate',
        weekly_frequency: 3,
        sex: null,
        height_cm: 172,
        weight_kg: 68.5,
        injuries: [{ area: 'shoulder', note: 'old strain' }],
        lang: 'en',
      })
      expect(puts).toHaveLength(1)
      await expect(dialog).toBeHidden()

      // 首頁：清單來自目錄，可用的能點、即將推出的分開列且不能點。期望值從同一個端點讀，範例檔加動作不用改測試
      const { exercises } = (await (await page.request.get('/api/exercises')).json()) as {
        exercises: { status: string; name: { en: string } }[]
      }
      const names = (available: boolean) => exercises.filter((e) => (e.status === 'available') === available).map((e) => e.name.en)
      expect(names(true)).toContain('Dumbbell biceps curl')
      expect(names(false).length).toBeGreaterThan(0)
      await expect(page.getByTestId('exercises-available').getByRole('link')).toHaveCount(names(true).length)
      for (const [i, name] of names(true).entries())
        await expect(page.getByTestId('exercises-available').getByRole('link').nth(i)).toContainText(name)
      const soon = page.getByTestId('exercises-coming-soon')
      await expect(soon.getByRole('listitem')).toHaveCount(names(false).length)
      await expect(soon.getByRole('listitem')).toContainText(names(false)) // 每一列依序含名稱（另有「即將推出」標籤）
      await expect(soon.getByRole('link')).toHaveCount(0)
      await shot('home')

      // 重新整理：不再跳表單，背景頁看得到剛存的值
      await page.reload()
      await expect(page.getByTestId('exercises-available')).toBeVisible()
      await expect(page.getByRole('dialog')).toHaveCount(0)
      await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Profile' }).click()
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('Your background')
      await expect(page.getByRole('textbox', { name: /Nickname/ })).toHaveValue('Alex')
      await expect(page.getByRole('radio', { name: 'Intermediate' })).toBeChecked()
      await expect(page.getByRole('spinbutton', { name: 'Height (cm)' })).toHaveValue('172')
      await expect(page.getByRole('spinbutton', { name: 'Weight (kg)' })).toHaveValue('68.5')
      await expect(page.getByRole('checkbox', { name: 'Shoulder' })).toBeChecked()
      await shot('profile')

      expect(puts).toHaveLength(1)
      expect(errors).toEqual([])
    })
  })
}

test('設定頁切到 3 位示範使用者，背景跟著換；切回「我自己」還原原本的代號', async ({ page }) => {
  await page.goto('/settings')
  const userId = page.getByTestId('user-id')
  const own = (await userId.textContent())!
  expect(own).toMatch(/^[a-z0-9_-]{3,64}$/)
  const demos = page.getByRole('group', { name: 'Demo users' })
  const nav = page.getByRole('navigation', { name: 'Main' })

  const cases = [
    { label: /^Demo: beginner/, id: 'demo_novice', nickname: '小新', level: 'Beginner', shoulder: false },
    { label: /^Demo: shoulder injury/, id: 'demo_injured', nickname: '阿傑', level: 'Intermediate', shoulder: true },
    { label: /^Demo: advanced/, id: 'demo_advanced', nickname: 'Mia', level: 'Advanced', shoulder: false },
  ]
  for (const c of cases) {
    await nav.getByRole('link', { name: 'Settings' }).click()
    await demos.getByRole('radio', { name: c.label }).check()
    await expect(userId).toHaveText(c.id)
    await nav.getByRole('link', { name: 'Profile' }).click()
    await expect(page.getByText('This is a demo user.', { exact: false })).toBeVisible()
    await expect(page.getByRole('textbox', { name: /Nickname/ })).toHaveValue(c.nickname)
    await expect(page.getByRole('radio', { name: c.level })).toBeChecked()
    await expect(page.getByRole('checkbox', { name: 'Shoulder' })).toBeChecked({ checked: c.shoulder })
  }

  await nav.getByRole('link', { name: 'Settings' }).click()
  await demos.getByRole('radio', { name: /^Me/ }).check()
  await expect(userId).toHaveText(own)
  await page.reload()
  await expect(userId).toHaveText(own)
})

test('清單來自資料：mock 換成只有一個動作的情境，首頁只剩一張卡', async ({ page }) => {
  await page.route('**/api/exercises', (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('scenario', 'one_exercise')
    return route.continue({ url: url.toString() })
  })
  await page.goto('/')
  await page.getByRole('dialog').getByRole('button', { name: 'Later' }).click()
  await expect(page.getByTestId('exercises-available').getByRole('listitem')).toHaveCount(1)
  await expect(page.getByTestId('exercises-available')).toContainText('Dumbbell biceps curl')
  await expect(page.getByTestId('exercises-coming-soon')).toHaveCount(0)
  await expect(page.locator('[data-exercise]')).toHaveCount(1)
})
