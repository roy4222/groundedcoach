/// <reference lib="dom" />
import { expect, test, type Page } from '@playwright/test'
import { CUES, MID } from '../src/lib/coach/cues.ts'
import { FPS, H, synth, W, type Key, type Pose } from '../src/lib/live/fixtures/synth.ts'
import { serveBackendCatalog } from './exercises.shared.ts'

/**
 * ROY-785 PR4 徒手三個動作的即時頁（mock）：深蹲、扶牆挺身、弓箭步。目錄上架是 PR5：這裡用真後端會回的目錄
 * （三個還是即將推出），選動作卡片不列它們，直接開 `/live/<動作>` 才進得去。
 * 姿勢來源用重播骨架點（開發模式的 `?pose=`）：合成骨架（src/lib/live/fixtures/synth.ts，和單元測試同一套），
 * 每個動作 3 下：第 1、3 下做對，第 2 下故意做錯一條。
 * 看得到：次數、每一下對錯（中央次數的顏色、小卡的色條）、Coach G 那一句（cues.ts 的固定句）；
 * 同意送雲端也不呼叫 `/api/live/reps`（三個動作都沒有決策模型的題庫，只看瀏覽器規則）。
 */

type Bodyweight = 'squat' | 'wall_push_up' | 'lunge'
/** halves：細節裡這一下前半、後半的名字 */
type Case = { name: string; rest: Pose; good: Pose; bad: Pose; rule: string; mid?: boolean; halves: [string, string] }
const CASES: Record<Bodyweight, Case> = {
  // 第 2 下只蹲到 108°（還算一下）：蹲不夠深
  squat: { name: '深蹲', rest: { angle: 178, lean: 5, arm: 2 }, good: { angle: 88, lean: 35, arm: 35 }, bad: { angle: 108, lean: 35, arm: 35 }, rule: 'depth', halves: ['下蹲', '起身'] },
  // 第 2 下身體在髖折 25°：身體沒成一直線（做到一半就看得出來，泡泡下面先提醒）
  wall_push_up: {
    name: '扶牆挺身',
    rest: { angle: 170, lean: 25, arm: 0 },
    good: { angle: 95, lean: 25, arm: 0 },
    bad: { angle: 95, lean: 25, arm: 25 },
    rule: 'body_straight',
    mid: true,
    halves: ['靠向牆', '推回'],
  },
  // 第 2 下前腿小腿前傾 40°（大腿照樣蹲到接近水平）：前膝往前推太多
  lunge: { name: '弓箭步', rest: { angle: 175, lean: 5, arm: 5 }, good: { angle: 88, lean: 8, arm: 8 }, bad: { angle: 60, lean: 8, arm: 40 }, rule: 'shin_upright', halves: ['下蹲', '起身'] },
}
const LEAD_SEC = 1.5
const REST_SEC = 6

/** 前面站 1.5 秒；每一下 1 秒到位、1.5 秒回起點、停 1 秒；最後停 6 秒。 */
function fixture(ex: Bodyweight) {
  const c = CASES[ex]
  const keys: Key[] = [{ sec: 0, ...c.rest }, { sec: LEAD_SEC, ...c.rest }]
  for (const top of [c.good, c.bad, c.good]) keys.push({ sec: 1, ...top }, { sec: 1.5, ...c.rest }, { sec: 1, ...c.rest })
  keys.push({ sec: REST_SEC, ...c.rest })
  return { w: W, h: H, fps: FPS, frames: synth(ex, keys) }
}

const poseUrl = (ex: Bodyweight) => `/__e2e__/bodyweight-${ex}.json`
const PRAISE_ZH = /^第 [13] 下：(漂亮|很穩|就是這樣|標準|保持住|節奏很好)$/

type Log = { texts: string[]; pops: string[]; alerts: string[] }

/** 記下泡泡每次換的句子、中央次數（第幾下:顏色）、做到一半的提醒（第幾下:規則:文字）。 */
async function record(page: Page) {
  await page.getByTestId('live-coach').waitFor()
  await page.evaluate(() => {
    const w = window as unknown as { bwLog: Log }
    const log: Log = (w.bwLog = { texts: [], pops: [], alerts: [] })
    const push = (xs: string[], x: string) => xs.at(-1) !== x && xs.push(x)
    const note = () => {
      const text = document.querySelector('[data-testid="live-coach"] [data-testid="coach-text"]')?.textContent
      if (text) push(log.texts, text)
      const pop = document.querySelector('[data-testid="live-rep-pop"]')
      if (pop) push(log.pops, `${pop.getAttribute('data-rep')}:${pop.getAttribute('data-tone')}`)
      const alert = document.querySelector('[data-testid="live-mid-alert"]')
      const rep = alert?.getAttribute('data-rep')
      // 提醒出現時那一下的小卡有了沒（before＝還沒結算就先提醒）
      const when = rep != null && document.querySelector(`[data-testid="live-reps"] [data-rep="${rep}"]`) ? 'after' : 'before'
      if (alert) push(log.alerts, `${rep}:${alert.getAttribute('data-rule')}:${when}:${alert.textContent?.trim()}`)
    }
    note()
    new MutationObserver(note).observe(document.querySelector('[data-testid="live-page"]')!, { subtree: true, childList: true, attributes: true, characterData: true })
  })
  return () => page.evaluate(() => (window as unknown as { bwLog: Log }).bwLog)
}

test('目錄還沒上架（PR5）：選動作卡片不列深蹲、扶牆挺身、弓箭步', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('gc.settings.lang', JSON.stringify('zh')))
  const catalog = await serveBackendCatalog(page)
  expect(catalog.exercises.filter((e) => e.status === 'coming_soon').map((e) => e.id)).toEqual(['lunge', 'squat', 'wall_push_up'])
  await page.goto('/live')
  const picker = page.getByTestId('exercise-picker')
  await expect(picker.locator('[data-exercise]')).toHaveCount(5)
  for (const id of ['squat', 'wall_push_up', 'lunge']) await expect(picker.locator(`[data-exercise="${id}"]`)).toHaveCount(0)
})

for (const ex of Object.keys(CASES) as Bodyweight[]) {
  const c = CASES[ex]
  test(`${ex}：直接開即時頁，3 下計 3 下；第 2 下標要改、Coach G 講 cues.ts 的那一句；沒有呼叫 /api/live/reps`, async ({ page }, info) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    const judged: string[] = []
    page.on('request', (r) => new URL(r.url()).pathname === '/api/live/reps' && judged.push(r.method()))
    await page.route('**/api/live/reps', (route) => route.fulfill({ status: 500, json: { error: { code: 'unexpected', message: 'should not be called' } } }))
    await page.route(`**${poseUrl(ex)}`, (route) => route.fulfill({ json: fixture(ex) }))
    await serveBackendCatalog(page)
    // 同意送雲端：別的動作這時會每一下問模型；這三個動作不問
    await page.addInitScript(() => {
      localStorage.setItem('gc.settings.lang', JSON.stringify('zh'))
      localStorage.setItem('gc.settings.consentCloud', JSON.stringify(true))
    })
    // idle=30：這組不會在斷言途中自動結束（結束後小卡歸零）
    await page.goto(`/live/${ex}?pose=${encodeURIComponent(poseUrl(ex))}&speed=2&idle=30`)
    const log = await record(page)
    await expect(page.getByTestId('live-score')).toContainText(c.name)

    await expect(page.getByTestId('live-reps').locator('[data-rep]')).toHaveCount(3, { timeout: 60_000 })
    await expect.poll(async () => (await log()).texts.some((s) => s.startsWith('第 3 下：')), { timeout: 30_000 }).toBe(true)
    // 每一下：第 1、3 下綠、第 2 下紅；小卡的色條第 2 下只有一條要改
    const { texts, pops, alerts } = await log()
    expect(pops.filter((p) => !p.endsWith(':pending')), `中央次數（全部：${pops.join(' ')}）`).toEqual(['1:ok', '2:fix', '3:ok'])
    const card = (n: number) => page.locator(`[data-testid="live-reps"] [data-rep="${n}"]`)
    await expect(card(1).locator('[data-status="fix"]')).toHaveCount(0)
    await expect(card(2).locator('[data-status="fix"]')).toHaveCount(1)
    await expect(card(3).locator('[data-status="fix"]')).toHaveCount(0)
    await expect(card(2)).toHaveAttribute('data-judge-source', 'rule-only')
    // Coach G：做錯那一下講 cues.ts 的固定句（錯在哪＋怎麼改，沒有數字），做對是短句稱讚
    const said = texts.filter((s) => /^第 \d 下：/.test(s))
    expect(said, `泡泡（全部：${texts.join(' | ')}）`).toEqual([expect.stringMatching(PRAISE_ZH), `第 2 下：${CUES[ex]![c.rule]!.live.zh}`, expect.stringMatching(PRAISE_ZH)])
    expect(said[1]).toMatch(/^第 2 下：[^0-9０-９°]+$/)
    expect(said.some((s) => s.includes('判斷中')), '不問模型：不會出現判斷中').toBe(false)
    // 做到一半就看得出來的（扶牆挺身的身體直線）：還沒結算就在泡泡下面先提醒（cues.ts 的 MID）
    if (c.mid) expect(alerts.find((a) => a.startsWith('2:')), `做到一半的提醒（全部：${alerts.join(' | ')}）`).toBe(`2:${c.rule}:before:第 2 下：${MID[ex]![c.rule]!.zh}`)
    else expect(alerts, '沒有做到一半的提醒').toEqual([])
    // 細節最上面的狀態：同意了也寫「沒有問模型」；這一下前半、後半各幾秒（扶牆挺身是靠向牆、推回）
    await expect(page.getByTestId('live-status-judging')).toHaveText('沒有問模型（只看瀏覽器規則）')
    await expect(page.getByTestId('live-status-tempo')).toHaveText(new RegExp(`^第 3 下：${c.halves[0]} \\d+\\.\\d 秒、${c.halves[1]} \\d+\\.\\d 秒$`))
    // 沒有速度規則：小卡不畫速度條，也不寫速度條的圖例
    await expect(page.getByTestId('live-reps').locator('[data-tempo]')).toHaveCount(0)
    await expect(page.getByTestId('live-reps')).not.toContainText('細條')
    await page.screenshot({ path: info.outputPath(`live-${ex}.png`) })

    // 骨架點播完還是沒有呼叫每一下問模型的端點
    await expect.poll(async () => Number(await page.getByTestId('live-page').getAttribute('data-now')), { timeout: 60_000 }).toBeGreaterThan(LEAD_SEC + 3 * 3.5 + REST_SEC - 0.2)
    expect(judged, '沒有呼叫 /api/live/reps').toEqual([])
    expect(errors).toEqual([])
  })
}

/**
 * 同意框照實寫（ROY-785 PR5b）：徒手三個動作沒有決策模型的題庫，整組影片照樣上傳給 AI 教練分析，但關鍵幀不送模型；
 * 肩推即時頁也不問模型，但有題庫，上傳後每一下照樣送 3 張關鍵幀，照原本的寫。細節面板寫一句「以報告的查核為準」（中性，不放大、不用警告色）。
 */
const CONSENT = {
  squat: { rest: CASES.squat.rest, noModel: true },
  wall_push_up: { rest: CASES.wall_push_up.rest, noModel: true },
  lunge: { rest: CASES.lunge.rest, noModel: true },
  shoulder_press: { rest: { angle: 80, lean: 0, arm: 80 }, noModel: false },
} as const
const CONSENT_TEXT = {
  zh: {
    noModel: '會錄下這組，整組影片上傳給 AI 教練分析；這個動作不問雲端決策模型，關鍵幀不會送給模型。影片與關鍵幀 24 小時後刪除。只拍你自己。',
    keyframes: '會錄下這組，每一下 3 張關鍵幀送雲端決策模型；影片與關鍵幀 24 小時後刪除。只拍你自己。',
    final: '即時判斷用瀏覽器規則算，最後以報告的查核為準',
  },
  en: {
    noModel:
      'Each set is recorded and the whole video is uploaded for the AI coach to analyze. This exercise does not ask the cloud AI model, so no still frames go to it. Video and frames are deleted after 24 hours. Only film yourself.',
    keyframes: 'Each set is recorded. For each rep, 3 still frames go to a cloud AI model. Video and frames are deleted after 24 hours. Only film yourself.',
    final: "Live checks are computed by browser rules; the report's check is final.",
  },
} as const

for (const [ex, c] of Object.entries(CONSENT) as [keyof typeof CONSENT, (typeof CONSENT)[keyof typeof CONSENT]][]) {
  for (const lang of ['zh', 'en'] as const) {
    test(`${ex}（${lang}）：沒同意時的同意框照實寫${c.noModel ? '（關鍵幀不送模型）' : '（每一下 3 張關鍵幀）'}；細節寫「以報告的查核為準」`, async ({ page }) => {
      const errors: string[] = []
      page.on('pageerror', (e) => errors.push(e.message))
      const url = `/__e2e__/consent-${ex}.json`
      await page.route(`**${url}`, (route) => route.fulfill({ json: { w: W, h: H, fps: FPS, frames: synth(ex, [{ sec: 0, ...c.rest }, { sec: 3, ...c.rest }]) } }))
      await serveBackendCatalog(page)
      await page.addInitScript((l) => localStorage.setItem('gc.settings.lang', JSON.stringify(l)), lang)
      await page.goto(`/live/${ex}?pose=${encodeURIComponent(url)}&idle=30`)
      const text = CONSENT_TEXT[lang]
      await expect(page.getByTestId('live-consent')).toHaveAttribute('data-state', 'ask')
      await expect(page.getByTestId('live-consent-body')).toHaveText(c.noModel ? text.noModel : text.keyframes)
      const note = page.getByTestId('live-status-final')
      await expect(note).toHaveText(text.final)
      // 中性：小字、不用要改（紅）的顏色
      await expect(note).toHaveClass(/text-xs/)
      await expect(note).not.toHaveClass(/gc-fix|gc-accent/)
      expect(errors).toEqual([])
    })
  }
}
