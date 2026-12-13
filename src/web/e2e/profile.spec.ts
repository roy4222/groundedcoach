import { expect, test, type Page, type Request } from '@playwright/test'

// 背景表單（mock：同源 Worker 回合約範例檔）。截圖存在 test-results/ 底下（PR 附圖用）。
// ROY-755 從 home-profile.spec.ts 拆出來：第一次進站不再自動跳表單，表單在 /profile（之後 T6b 搬進設定頁）。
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
  test.describe(`背景 ${viewport.width}×${viewport.height}`, () => {
    test.use({ viewport })

    test('背景表單：身高 30、體重 -5 被擋且不送 PUT；合理的值送出，重新整理後還在', async ({ page }, testInfo) => {
      const errors = noErrors(page)
      const puts = trackPuts(page)
      const shot = (name: string) => page.screenshot({ path: testInfo.outputPath(`${name}-${viewport.width}.png`), fullPage: true })

      await page.goto('/profile')
      const form = page.getByRole('form', { name: 'Your background' })
      await expect(form).toBeVisible()
      await expect(form.getByTestId('profile-why')).toHaveText(
        'Your background only changes how many points a report lists, its tone, and your rest time. It never changes how your form is judged.',
      )
      await shot('profile-form')

      // 守門（先紅後綠的紅）：不合理的值 → 逐欄顯示原因，不送 PUT
      const height = form.getByRole('spinbutton', { name: 'Height (cm)' })
      const weight = form.getByRole('spinbutton', { name: 'Weight (kg)' })
      await height.fill('30')
      await weight.fill('-5')
      await form.getByRole('button', { name: 'Save' }).click()
      await expect(form.getByRole('status')).toHaveText('Not saved. Fix the fields marked below.')
      // 門檻全取自合約 C1c（身高 ≥50、體重 >0；PM 12/11），前端不另訂
      await expect(form.locator('[data-error-for="height_cm"]')).toHaveText('Must be at least 50.')
      await expect(form.locator('[data-error-for="weight_kg"]')).toHaveText('Must be more than 0.')
      await expect(height).toHaveAttribute('aria-invalid', 'true')
      await expect(weight).toHaveAttribute('aria-invalid', 'true')
      // 不經按鈕：在欄位裡按 Enter 送出表單，一樣擋
      await weight.press('Enter')
      await expect(form.getByRole('status')).toHaveText('Not saved. Fix the fields marked below.')
      expect(puts).toHaveLength(0)
      await shot('blocked')

      // 瀏覽器認不得的數字（`1e`，輸入框的 value 是空字串）：不會悄悄存成「不填」，一樣交給合約擋
      await weight.fill('')
      await weight.pressSequentially('1e')
      await expect(weight).not.toHaveAttribute('aria-invalid', 'true') // 改過的欄位先收掉舊原因
      await form.getByRole('button', { name: 'Save' }).click()
      await expect(form.locator('[data-error-for="weight_kg"]')).toHaveText('Enter a number.')
      expect(puts).toHaveLength(0)

      // 綠：合理的值 → 送出一次 PUT，body 就是合約的 ProfileUpdate（mock 照合約驗，不合回 400）
      await form.getByRole('textbox', { name: /Nickname/ }).fill('Alex')
      await form.getByRole('radio', { name: 'Intermediate' }).check()
      await form.getByRole('spinbutton', { name: 'Workouts per week' }).fill('3')
      await height.fill('172')
      await expect(height).not.toHaveAttribute('aria-invalid', 'true')
      await weight.fill('68.5')
      await form.getByRole('checkbox', { name: 'Shoulder' }).check()
      await form.getByRole('textbox', { name: 'Details: Shoulder' }).fill('old strain')
      const [put] = await Promise.all([
        page.waitForResponse((r) => r.request().method() === 'PUT' && PROFILE_PUT.test(new URL(r.url()).pathname)),
        form.getByRole('button', { name: 'Save' }).click(),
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
      // 原本在彈窗裡：存好彈窗關掉。表單在頁面上：存好顯示「已儲存」
      await expect(form.getByRole('status')).toHaveText('Saved.')

      // 重新整理：背景頁看得到剛存的值
      await page.reload()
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

// ROY-789：存好背景後連到「不屬於任何工作的 MCP 呼叫」（/agent-log/other）；存不進去不給連結。
test.describe('存好背景後的 MCP 紀錄連結', () => {
  test.use({ viewport: { width: 1280, height: 800 } })

  const fillValid = async (page: Page) => {
    const form = page.getByRole('form', { name: 'Your background' })
    await expect(form).toBeVisible()
    await form.getByRole('radio', { name: 'Intermediate' }).check()
    await form.getByRole('spinbutton', { name: 'Workouts per week' }).fill('3')
    await form.getByRole('spinbutton', { name: 'Height (cm)' }).fill('172')
    await form.getByRole('spinbutton', { name: 'Weight (kg)' }).fill('68.5')
    return form
  }

  test('存好 → 出現「See the MCP log for this save」→ 點進去看到 profile_save 那列（mock 範例）', async ({ page }, testInfo) => {
    const errors = noErrors(page)
    await page.goto('/profile')
    const form = await fillValid(page)
    const link = page.getByTestId('profile-mcp-log')
    await expect(link).toHaveCount(0) // 還沒存
    await form.getByRole('button', { name: 'Save' }).click()
    await expect(form.getByRole('status')).toHaveText('Saved.')
    await expect(link).toHaveText('See the MCP log for this save →')
    await page.screenshot({ path: testInfo.outputPath('profile-saved-link.png'), fullPage: true })
    // 改了值：「已儲存」收掉，連結也收掉
    await form.getByRole('spinbutton', { name: 'Workouts per week' }).fill('4')
    await expect(link).toHaveCount(0)
    await form.getByRole('button', { name: 'Save' }).click()
    await expect(link).toBeVisible()

    await link.click()
    await expect(page).toHaveURL(/\/agent-log\/other$/)
    await expect(page.getByTestId('agent-log')).toHaveAttribute('data-state', 'ready')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Other MCP calls (not part of an analysis)')
    const rows = page.locator('tr[data-row]')
    await expect(rows.first()).toContainText('profile_save')
    await expect(rows.first().locator('[data-arg-keys]')).toHaveText('profile, user_id')
    expect(errors).toEqual([])
  })

  test('存不進去（後端 500）、被擋（不合理的值）都不給連結', async ({ page }) => {
    await page.route(PROFILE_PUT, (route) =>
      route.request().method() === 'PUT'
        ? route.fulfill({ status: 500, json: { error: { code: 'internal', message: 'profile could not be saved; see server log' } } })
        : route.fallback(),
    )
    await page.goto('/profile')
    const form = await fillValid(page)
    await form.getByRole('button', { name: 'Save' }).click()
    await expect(form.getByRole('status')).toContainText("Couldn't save")
    await expect(page.getByTestId('profile-mcp-log')).toHaveCount(0)

    await form.getByRole('spinbutton', { name: 'Height (cm)' }).fill('30')
    await form.getByRole('button', { name: 'Save' }).click()
    await expect(form.getByRole('status')).toHaveText('Not saved. Fix the fields marked below.')
    await expect(page.getByTestId('profile-mcp-log')).toHaveCount(0)
  })
})
