import { expect, test } from '@playwright/test'

// /dev/hud（只在開發模式）：共用 HUD 元件在真的瀏覽器裡的行為。手機、桌機各跑一次。
const SIZES = [
  { width: 390, height: 844 },
  { width: 1440, height: 900 },
]

for (const viewport of SIZES) {
  test.describe(`/dev/hud ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport })

    test('每下小卡列捲到目前那一下，而且那張卡整張看得到', async ({ page }) => {
      await page.goto('/dev/hud')
      const card = page.locator('[data-rep][aria-current="true"]')
      await expect(card).toHaveAttribute('data-rep', '8')
      const strip = card.locator('..')
      await expect.poll(() => strip.evaluate((s) => s.scrollLeft)).toBeGreaterThan(0)
      // smooth 捲動：等它停在整張看得到的位置
      await expect
        .poll(() =>
          card.evaluate((c) => {
            const s = c.parentElement!.getBoundingClientRect()
            const r = c.getBoundingClientRect()
            return r.left >= s.left - 0.5 && r.right <= s.right + 0.5
          }),
        )
        .toBe(true)
    })

    test('舞台的畫布畫出骨架，線的顏色是 --gc-bone', async ({ page }) => {
      await page.goto('/dev/hud')
      const canvas = page.getByTestId('hud-demo').locator('canvas')
      await expect(canvas).toHaveCount(1)
      const count = () =>
        canvas.evaluate((c: HTMLCanvasElement) => {
          const hex = getComputedStyle(c).getPropertyValue('--gc-bone').trim().replace('#', '')
          const [r, g, b] = [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16))
          const { data } = c.getContext('2d')!.getImageData(0, 0, c.width, c.height)
          let painted = 0
          let bone = 0
          for (let i = 0; i < data.length; i += 4) {
            if (data[i + 3]! > 0) painted++
            if (data[i] === r && data[i + 1] === g && data[i + 2] === b && data[i + 3] === 255) bone++
          }
          return { painted, bone }
        })
      await expect.poll(async () => (await count()).bone).toBeGreaterThan(50)
      expect((await count()).painted).toBeGreaterThan(500)
    })
  })
}
