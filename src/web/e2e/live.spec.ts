/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'

/**
 * ROY-764 即時頁（mock）：姿勢來源用「重播骨架點」（開發模式的 `?pose=`），CI 不開鏡頭、不跑 MediaPipe。
 * 夾具：側面彎舉（Kimmerle，CC BY）的前 3 下，前面墊 1.5 秒站著、後面停在放到底 6 秒，2 倍速播。
 * API 全打 mock（dev server 的 Worker）：上傳拿到 job_id、輪詢約 10 秒到 done、讀報告。
 */

type Frame = { t: number; p: unknown }
const KIMMERLE = JSON.parse(readFileSync(join(import.meta.dirname, '../src/lib/live/fixtures/bicep_curl_side_kimmerle.json'), 'utf8')) as {
  w: number
  h: number
  fps: number
  frames: Frame[]
}
const LEAD_SEC = 1.5
const REST_SEC = 6
const FPS = 12

function threeRepsFixture() {
  const reps = KIMMERLE.frames.filter((f) => f.t <= 11.1)
  const still = (p: unknown, from: number, sec: number) => Array.from({ length: Math.round(sec * FPS) }, (_, i) => ({ t: from + i / FPS, p }))
  const lead = still(reps[0].p, 0, LEAD_SEC)
  const body = reps.map((f) => ({ ...f, t: f.t + LEAD_SEC }))
  const tail = still(body.at(-1)!.p, body.at(-1)!.t + 1 / FPS, REST_SEC)
  return { w: KIMMERLE.w, h: KIMMERLE.h, fps: FPS, frames: [...lead, ...body, ...tail] }
}

const POSE_URL = '/__e2e__/pose-3reps.json'
const LIVE = `/live/bicep_curl?pose=${encodeURIComponent(POSE_URL)}&speed=2`

/** 真後端的目錄（同 figure.spec.ts）：mock 的範例目錄只有彎舉可用，換動作要有第二個動作。 */
function backendCatalog() {
  const dir = join(import.meta.dirname, '../../groundedcoach/exercises')
  const ids = ['bent_over_row', 'bicep_curl', 'goblet_squat', 'lateral_raise', 'shoulder_press']
  return { exercises: ids.map((id) => ({ id, ...JSON.parse(readFileSync(join(dir, id, 'catalog.json'), 'utf8')) })) }
}

async function setup(page: Page, settings: Record<string, unknown>) {
  const posts: { body: string }[] = []
  const heavy: string[] = []
  page.on('request', (r) => {
    const url = new URL(r.url())
    if (r.method() === 'POST' && url.pathname === '/api/jobs') posts.push({ body: r.postDataBuffer()?.toString('latin1') ?? '' })
    if (/\.(task|wasm)$/.test(url.pathname) || url.pathname.includes('tasks-vision')) heavy.push(url.pathname)
  })
  await page.route(`**${POSE_URL}`, (route) => route.fulfill({ json: threeRepsFixture() }))
  await page.addInitScript((s) => {
    for (const [k, v] of Object.entries(s)) localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
  }, settings)
  return { posts, heavy }
}

/** 在頁面裡記下每下小卡數量的每次變化、AI 教練面板狀態的每次變化（輪詢會漏掉很快的變化）。 */
async function record(page: Page) {
  await page.getByTestId('live-reps').waitFor()
  await page.evaluate(() => {
    const w = window as unknown as { repCounts: number[]; coachStates: string[] }
    w.repCounts = []
    w.coachStates = []
    const reps = document.querySelector('[data-testid="live-reps"]')!
    const coach = document.querySelector('[data-testid="live-coach"]')!
    const log = () => {
      const n = reps.querySelectorAll('[data-rep]').length
      if (w.repCounts.at(-1) !== n) w.repCounts.push(n)
      const s = coach.getAttribute('data-state')!
      if (w.coachStates.at(-1) !== s) w.coachStates.push(s)
    }
    log()
    new MutationObserver(log).observe(document.querySelector('[data-testid="live-page"]')!, { subtree: true, childList: true, attributes: true })
  })
  return {
    repCounts: () => page.evaluate(() => (window as unknown as { repCounts: number[] }).repCounts),
    coachStates: () => page.evaluate(() => (window as unknown as { coachStates: string[] }).coachStates),
  }
}

for (const { tag, viewport } of [
  { tag: '1440x900', viewport: { width: 1440, height: 900 } },
  { tag: '390x844', viewport: { width: 390, height: 844 } },
]) {
  test(`${tag}：小卡逐下增加 → 最後一下結算 4 秒後自動結束、上傳一次 → 查核中 → 查核結果`, async ({ page }, info) => {
    test.setTimeout(90_000)
    await page.setViewportSize(viewport)
    const { posts, heavy } = await setup(page, { lang: 'zh', consentCloud: true })
    await page.goto(LIVE)
    const log = await record(page)
    await expect(page.getByTestId('live-consent')).toHaveCount(0) // 同意過：不再問
    await expect(page.getByTestId('live-rec')).toBeVisible()

    // 倒數：最後一下結算 1 秒後出現
    await expect(page.getByTestId('live-hint')).toHaveText(/秒後結束這組/, { timeout: 15_000 })
    await expect.poll(() => posts.length, { timeout: 10_000 }).toBe(1)
    const counts = await log.repCounts()
    expect(counts.slice(0, counts.indexOf(3) + 1), '小卡逐下增加（每次只多 1 張）').toEqual([0, 1, 2, 3])
    expect(counts.at(-1), '結束一組後次數歸零').toBe(0)
    expect(posts[0].body).toContain('name="exercise"\r\n\r\nbicep_curl')
    expect(posts[0].body).toContain('name="consent_cloud"\r\n\r\ntrue')
    expect(posts[0].body).toContain('name="lang"\r\n\r\nzh')

    const coach = page.getByTestId('live-coach')
    await expect(coach).toContainText('AI 教練查核中')
    await expect(coach).toHaveAttribute('data-state', 'done', { timeout: 30_000 })
    await expect(coach.locator('[data-verdict="verified"]').first()).toBeVisible()
    await expect(coach).toContainText('後端已查核')
    await expect(coach.getByRole('link', { name: '看這組完整報告' })).toHaveAttribute('href', /^\/report\/demo-bicep-0001$/)
    const states = await log.coachStates()
    expect(states.filter((s) => s !== 'uploading'), '面板依序：等待 → 查核中 → 查核結果').toEqual(['idle', 'running', 'done'])

    if (tag === '390x844') {
      // 手機第一個畫面：影片、分數標頭、第一句 AI 建議都在 844 高以內
      for (const el of [page.locator('[data-testid="live-page"] video'), page.getByText('即時分數'), coach.locator('li').first()]) {
        const box = (await el.boundingBox())!
        expect(box.y + Math.min(box.height, 40), `${await el.evaluate((e) => e.tagName)} 要在第一個畫面`).toBeLessThan(844 - 56)
      }
    }
    await page.screenshot({ path: info.outputPath(`live-${tag}.png`) })

    // 夾具播完就沒有下一組：只上傳一次；重播骨架點不載 MediaPipe
    await page.waitForTimeout(2000)
    expect(posts).toHaveLength(1)
    expect(heavy).toEqual([])
  })
}

test('不同意：不錄不送，面板寫明只有即時提示（英文模式沒有中文字）', async ({ page }) => {
  test.setTimeout(60_000)
  const { posts } = await setup(page, { lang: 'en' })
  await page.goto(LIVE)
  const consent = page.getByTestId('live-consent')
  await expect(consent).toHaveAttribute('data-state', 'ask')
  await consent.getByRole('button', { name: 'Not now' }).click()
  await expect(consent).toHaveText(/No cloud consent: live hints only/)
  await expect(page.getByTestId('live-reps').locator('[data-rep]')).toHaveCount(3, { timeout: 15_000 })
  await expect(page.getByTestId('live-rec')).toHaveCount(0)
  const coach = page.getByTestId('live-coach')
  await expect(coach).toHaveAttribute('data-state', 'declined', { timeout: 10_000 })
  await expect(coach).toContainText('Set done (3 reps). Not sent: live hints only.')
  await page.waitForTimeout(1000)
  expect(posts).toEqual([])
  const text = await page.getByTestId('live-page').innerText()
  expect(text.split('\n').filter((l) => /[一-鿿]/.test(l))).toEqual([])
})

test('換動作：錄到一半的片段不上傳', async ({ page }) => {
  test.setTimeout(60_000)
  const { posts } = await setup(page, { lang: 'zh', consentCloud: true })
  await page.route('**/api/exercises', (route) => route.fulfill({ json: backendCatalog() }))
  await page.goto(LIVE)
  await expect(page.getByTestId('live-rec')).toBeVisible()
  await expect(page.getByTestId('live-reps').locator('[data-rep]')).toHaveCount(1, { timeout: 15_000 })

  // 回選動作、換高腳杯深蹲（彎舉的骨架點在深蹲數不到次數：之後不會有新的一組）
  await page.getByRole('link', { name: '換動作' }).click()
  await expect(page).toHaveURL(/\/live\?pose=/)
  await page.locator('[data-exercise="goblet_squat"]').click()
  await expect(page).toHaveURL(/\/live\/goblet_squat\?pose=/)
  await expect(page.getByTestId('live-page')).toContainText('高腳杯深蹲')
  // 彎舉那段要是沒丟掉，2 倍速下約 6 秒內會自動結束並上傳
  await page.waitForTimeout(7000)
  expect(posts).toEqual([])
  await expect(page.getByTestId('live-coach')).toHaveAttribute('data-state', 'idle')
})
