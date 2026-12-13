import { expect, test } from '@playwright/test'

// 設定頁（mock）。ROY-755 從 home-profile.spec.ts 拆出來；設定頁改版（T6b）只改這支。
// 背景頁不在導覽 6 項裡（之後搬進設定頁），先直接開 /profile。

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
    await page.goto('/profile')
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
