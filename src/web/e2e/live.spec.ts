/// <reference lib="dom" />
import { existsSync, readdirSync, readFileSync } from 'node:fs'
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

/** 整支 Kimmerle（10 下）前面墊 1.5 秒站著：Start 倒數吃掉開頭、暫停又吃掉一段之後，後面還有下可以數。 */
function fullFixture() {
  const lead = Array.from({ length: Math.round(LEAD_SEC * FPS) }, (_, i) => ({ t: i / FPS, p: KIMMERLE.frames[0].p }))
  return { w: KIMMERLE.w, h: KIMMERLE.h, fps: FPS, frames: [...lead, ...KIMMERLE.frames.map((f) => ({ ...f, t: f.t + LEAD_SEC }))] }
}

/**
 * 整支 Kimmerle 補成每秒 30 幀（相鄰兩幀的點線性內插）。真的鏡頭和範例片是每秒 24–30 幀；夾具只有 12 幀，
 * 規則引擎平滑要等後面 2 幀才結算，12 幀時這 2 幀就佔 0.17 秒，量到的是夾具的幀率不是即時頁的延遲。
 */
function kimmerle30fps() {
  const src = KIMMERLE.frames as { t: number; p: number[][] | null }[]
  const frames: { t: number; p: number[][] | null }[] = []
  let j = 0
  for (let k = 0; k / 30 <= src.at(-1)!.t; k++) {
    const t = k / 30
    while (j < src.length - 2 && src[j + 1].t <= t) j++
    const [a, b] = [src[j], src[j + 1]]
    const w = Math.min(1, Math.max(0, (t - a.t) / (b.t - a.t)))
    frames.push({ t, p: a.p && b.p ? a.p.map((q, i) => q.map((v, m) => v + (b.p![i][m] - v) * w)) : w < 0.5 ? a.p : b.p })
  }
  return { w: KIMMERLE.w, h: KIMMERLE.h, fps: 30, frames }
}

/** Kimmerle 每一下放到底的時間（秒）：規則引擎對這支夾具算出的每一下結束點（Rep.end）。 */
const KIMMERLE_REP_ENDS = [3.84, 7.59, 11.09, 14.68, 18.1, 21.44, 24.52, 27.61, 30.7, 34.12]

/**
 * 每一下放到底後停 1 秒（30 幀的 Kimmerle，在每一下放到底的那一幀把姿勢定住 1 秒）。
 * 停在底部時規則引擎要等滿 0.5 秒才結算（不是下一下一開始舉就結算），是最慢的情況，10 下都這樣量。
 */
function kimmerlePaused30() {
  const fx = kimmerle30fps()
  const frames: { t: number; p: number[][] | null }[] = []
  let shift = 0
  let next = 0
  for (const f of fx.frames) {
    frames.push({ ...f, t: f.t + shift })
    if (next < KIMMERLE_REP_ENDS.length && f.t >= KIMMERLE_REP_ENDS[next]) {
      for (let k = 1; k <= 30; k++) frames.push({ t: f.t + shift + k / 30, p: f.p })
      shift += 1
      next++
    }
  }
  return { ...fx, frames }
}

const POSE_URL = '/__e2e__/pose-3reps.json'
const FULL_URL = '/__e2e__/pose-full.json'
const FAST_URL = '/__e2e__/pose-kimmerle30-paused.json'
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
  await page.route(`**${FULL_URL}`, (route) => route.fulfill({ json: fullFixture() }))
  await page.route(`**${FAST_URL}`, (route) => route.fulfill({ json: kimmerlePaused30() }))
  await page.addInitScript((s) => {
    for (const [k, v] of Object.entries(s)) localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
  }, settings)
  return { posts, heavy }
}

type Log = { repCounts: number[]; coachStates: string[]; countdowns: string[]; pops: string[]; kinds: string[] }

/**
 * 在頁面裡記下每下小卡數量、AI 教練面板狀態、倒數秒數的每次變化。輪詢會漏掉很快的變化；
 * 機器忙時重播也會變慢，所以斷言都看記下的順序和重播進度（data-now＝最新一幀的秒數），不看牆上時間。
 */
async function record(page: Page) {
  await page.getByTestId('live-reps').waitFor()
  await page.evaluate(() => {
    const w = window as unknown as { liveLog: Log }
    const log: Log = (w.liveLog = { repCounts: [], coachStates: [], countdowns: [], pops: [], kinds: [] })
    const push = <T,>(xs: T[], x: T) => xs.at(-1) !== x && xs.push(x)
    const q = (id: string) => document.querySelector(`[data-testid="${id}"]`)!
    const note = () => {
      push(log.repCounts, q('live-reps').querySelectorAll('[data-rep]').length)
      push(log.coachStates, q('live-coach').getAttribute('data-state')!)
      push(log.countdowns, q('live-hint').getAttribute('data-countdown') ?? '-')
      // ROY-781：中央跳出的次數（第幾下:顏色）、教練那一句的種類
      const pop = document.querySelector('[data-testid="live-rep-pop"]')
      if (pop) push(log.pops, `${pop.getAttribute('data-rep')}:${pop.getAttribute('data-tone')}`)
      push(log.kinds, q('live-coach').getAttribute('data-kind')!)
    }
    note()
    new MutationObserver(note).observe(q('live-page'), { subtree: true, childList: true, attributes: true })
  })
  return () => page.evaluate(() => (window as unknown as { liveLog: Log }).liveLog)
}

/** 等重播播到第 sec 秒（夾具時間）。 */
async function replayedTo(page: Page, sec: number) {
  await expect.poll(async () => Number(await page.getByTestId('live-page').getAttribute('data-now')), { timeout: 60_000 }).toBeGreaterThanOrEqual(sec)
}
const FIXTURE_END = LEAD_SEC + 11.1 + REST_SEC - 0.2

for (const { tag, viewport } of [
  { tag: '1440x900', viewport: { width: 1440, height: 900 } },
  { tag: '390x844', viewport: { width: 390, height: 844 } },
]) {
  test(`${tag}：小卡逐下增加 → 最後一下結算 4 秒後自動結束、上傳一次 → 查核中 → 查核結果`, async ({ page }, info) => {
    test.setTimeout(150_000)
    await page.setViewportSize(viewport)
    const { posts, heavy } = await setup(page, { lang: 'zh', consentCloud: true })
    await page.goto(LIVE)
    const log = await record(page)
    await expect(page.getByTestId('live-consent')).toHaveCount(0) // 同意過：不再問
    // Pi 串流的入口（P1-6）：在來源切換那一列，連到 /stream/<動作>
    await expect(page.getByTestId('live-pi-link')).toHaveAttribute('href', '/stream/bicep_curl')
    await expect(page.getByTestId('live-rec')).toBeVisible()
    // ROY-781：「結束並看總結」一開始就在，旁邊是這組的計時
    await expect(page.getByTestId('live-end')).toBeVisible()
    await expect(page.getByTestId('live-elapsed')).toContainText(/\d\d:\d\d/)

    await expect.poll(() => posts.length, { timeout: 60_000 }).toBe(1)
    const { repCounts, countdowns } = await log()
    expect(repCounts.slice(0, repCounts.indexOf(3) + 1), '小卡逐下增加（每次只多 1 張）').toEqual([0, 1, 2, 3])
    expect(repCounts.at(-1), '結束一組後次數歸零').toBe(0)
    // 倒數：結算 1 秒後出現，最後一下之後跑完 3、2、1 這組結束。夾具第 2、3 下之間在底部停了 1 秒多：
    // 那時會先出現 3，一開始舉就取消（活動量離開「放開」），所以只看最後一段
    expect(countdowns[0]).toBe('-')
    expect(countdowns.slice(-4), `倒數 3、2、1 秒後結束這組（全部：${countdowns.join(' ')}）`).toEqual(['3', '2', '1', '-'])
    expect(posts[0].body).toContain('name="exercise"\r\n\r\nbicep_curl')
    expect(posts[0].body).toContain('name="consent_cloud"\r\n\r\ntrue')
    expect(posts[0].body).toContain('name="lang"\r\n\r\nzh')
    // ROY-781：每一下中央跳出次數（夾具前 3 下都做對＝綠），教練那一句是稱讚
    const { pops, kinds } = await log()
    expect(pops.slice(0, 3), '每一下跳出次數，做對是綠色').toEqual(['1:ok', '2:ok', '3:ok'])
    expect(kinds, `教練先開場、每下稱讚（全部：${kinds.join(' ')}）`).toContain('praise')
    expect(kinds[0]).toBe('idle')

    // 查核前：分數是即時的平均；畫面上不寫「未查核」這類標籤（ROY-781，12/13 Boss 定案）
    await expect(page.getByTestId('live-score')).toHaveAttribute('data-source', 'local')
    await expect(page.getByTestId('live-page')).not.toContainText('未查核')
    const coach = page.getByTestId('live-coach')
    // 查核回來：教練只講一句總結，加「看完整總結」（完整清單只在報告頁）
    await expect(coach).toHaveAttribute('data-state', 'done', { timeout: 60_000 })
    await expect(coach).toHaveAttribute('data-kind', 'summary')
    await expect(coach.getByTestId('coach-text')).toHaveText(/^計入 \d+ 下，/)
    await expect(coach.getByRole('link', { name: '看完整總結' })).toHaveAttribute('href', /^\/report\/demo-bicep-0001$/)
    await expect(page.getByTestId('live-page')).not.toContainText('未查核')
    // 查核後（這組還沒開始下一下）：分數換成查核後的分數（和總結頁同一個算法，最後去總結頁核對），
    // 小卡換成報告每一下的結果，寫明以 AI 教練查核為準（P0-3）
    const score = page.getByTestId('live-score')
    await expect(score).toHaveAttribute('data-source', 'verified')
    await expect(score).toContainText('這組分數（AI 教練查核後）')
    await expect(score).not.toContainText('%')
    const liveScore = await score.getAttribute('data-score')
    expect(liveScore).toMatch(/^\d+$/)
    const cards = page.getByTestId('live-reps')
    await expect(cards).toHaveAttribute('data-source', 'verified')
    await expect(cards).toContainText('以 AI 教練查核為準')
    await expect(cards.locator('[data-rep]').first()).toBeVisible()
    await expect(cards).not.toContainText('100')
    const states = (await log()).coachStates
    expect(states.filter((s) => s !== 'uploading'), '面板依序：等待 → 查核中 → 查核結果').toEqual(['idle', 'running', 'done'])

    if (tag === '390x844') {
      // 手機舞台（P2-10）：影片照比例整支放得下（不裁頭腳）；上面的按鈕列、下面的提示列都在影片畫面外，不蓋到人
      const stage = (await page.locator('[data-testid="live-page"] video').boundingBox())!
      const contentH = stage.width * (KIMMERLE.h / KIMMERLE.w)
      expect(stage.height, '舞台比影片畫面高（上下留給按鈕列和提示列）').toBeGreaterThan(contentH)
      const contentTop = stage.y + (stage.height - contentH) / 2
      for (const chip of [page.getByRole('link', { name: '換動作' }), page.getByTestId('live-pi-link'), page.getByRole('button', { name: '骨架模型設定' })]) {
        const b = (await chip.boundingBox())!
        expect(b.y + b.height, '上面的按鈕列在影片畫面上方').toBeLessThanOrEqual(contentTop + 1)
      }
      const hint = (await page.getByTestId('live-hint').boundingBox())!
      expect(hint.y, '下面的提示列在影片畫面下方').toBeGreaterThanOrEqual(contentTop + contentH - 1)
      // 手機第一個畫面：影片、分數標頭、Coach G 的那一句都在 844 高以內（ROY-781：手機版 Coach G 浮在影片左下角）
      for (const el of [page.locator('[data-testid="live-page"] video'), page.getByTestId('live-score'), coach.getByTestId('coach-text')]) {
        const box = (await el.boundingBox())!
        expect(box.y + Math.min(box.height, 40), `${await el.evaluate((e) => e.tagName)} 要在第一個畫面`).toBeLessThan(844 - 56)
      }
    }
    await page.screenshot({ path: info.outputPath(`live-${tag}.png`) })

    // 夾具播完就沒有下一組：只上傳一次；重播骨架點不載 MediaPipe
    await replayedTo(page, FIXTURE_END)
    await page.waitForTimeout(500)
    expect(posts).toHaveLength(1)
    expect(heavy).toEqual([])

    // 點「看完整總結」：總結頁的大數字和即時頁查核後的一樣（ROY-781 reviewer P2-2：以前一邊是通過率 %、一邊是分數）
    await page.getByTestId('live-coach').getByRole('link', { name: '看完整總結' }).click()
    await expect(page).toHaveURL(/\/report\/demo-bicep-0001$/)
    await expect(page.getByTestId('score')).toHaveAttribute('data-score', liveScore!)
  })
}

test('不同意：不錄不送，面板寫明只有即時提示（英文模式沒有中文字）', async ({ page }) => {
  test.setTimeout(120_000)
  const { posts } = await setup(page, { lang: 'en' })
  await page.goto(LIVE)
  const consent = page.getByTestId('live-consent')
  await expect(consent).toHaveAttribute('data-state', 'ask')
  await consent.getByRole('button', { name: 'Not now' }).click()
  await expect(consent).toHaveText(/No cloud consent: live hints only/)
  await expect(page.getByTestId('live-reps').locator('[data-rep]')).toHaveCount(3, { timeout: 45_000 })
  await expect(page.getByTestId('live-rec')).toHaveCount(0)
  const coach = page.getByTestId('live-coach')
  await expect(coach).toHaveAttribute('data-state', 'declined', { timeout: 30_000 })
  await expect(coach).toContainText('Set done (3 reps). Not sent: live hints only.')
  await replayedTo(page, FIXTURE_END)
  expect(posts).toEqual([])
  const text = await page.getByTestId('live-page').innerText()
  expect(text.split('\n').filter((l) => /[一-鿿]/.test(l))).toEqual([])
})

test('換動作：錄到一半的片段不上傳', async ({ page }) => {
  test.setTimeout(120_000)
  const { posts } = await setup(page, { lang: 'zh', consentCloud: true })
  await page.route('**/api/exercises', (route) => route.fulfill({ json: backendCatalog() }))
  await page.goto(LIVE)
  await expect(page.getByTestId('live-rec')).toBeVisible()
  await expect(page.getByTestId('live-reps').locator('[data-rep]')).toHaveCount(1, { timeout: 45_000 })

  // 回選動作、換高腳杯深蹲（彎舉的骨架點在深蹲數不到次數：之後不會有新的一組）
  await page.getByRole('link', { name: '換動作' }).click()
  await expect(page).toHaveURL(/\/live\?pose=/)
  await page.locator('[data-exercise="goblet_squat"]').click()
  await expect(page).toHaveURL(/\/live\/goblet_squat\?pose=/)
  await expect(page.getByTestId('live-page')).toContainText('高腳杯深蹲')
  // 彎舉那段要是沒丟掉，它剩下的骨架點比整段夾具短：新的一輪播完時早就自動結束並上傳了
  await replayedTo(page, FIXTURE_END)
  await page.waitForTimeout(500)
  expect(posts).toEqual([])
  await expect(page.getByTestId('live-coach')).toHaveAttribute('data-state', 'idle')
})

/**
 * 一組結束時全域的休息倒數會跳出來：在手機上它不能蓋住面板的 AI 教練建議（ROY-764 後續）。
 * 不捲動，就看一組結束後使用者手上那個畫面：
 * 1. 第二句整句在即時頁看得到的範圍裡，四個角和中心點上面就是它自己，不是別的東西；
 * 2. 休息倒數和即時頁不重疊（即時頁讓出倒數的位置），所以第三句以後捲上來也不會被蓋住。
 */
test('390x844：一組結束跳出休息倒數，Coach G 的總結看得到、沒有被蓋住', async ({ page }, info) => {
  test.setTimeout(150_000)
  await page.setViewportSize({ width: 390, height: 844 })
  await setup(page, { lang: 'zh', consentCloud: true })
  await page.goto(LIVE)
  const coach = page.getByTestId('live-coach')
  await expect(coach).toHaveAttribute('data-state', 'done', { timeout: 90_000 })
  const rest = page.getByTestId('rest-timer')
  await expect(rest, '休息倒數照樣自動開始').toHaveAttribute('data-phase', 'running')
  // ROY-781：教練一次只講一句（以前是第二句），手機版浮在影片左下角
  const second = coach.getByTestId('coach-text')
  await expect(second).toBeVisible()
  await page.screenshot({ path: info.outputPath('live-rest-390x844.png') })

  const covered = await second.evaluate((li) => {
    const r = li.getBoundingClientRect()
    const live = document.querySelector('[data-testid="live-page"]')!.getBoundingClientRect()
    if (r.top < live.top || r.bottom > live.bottom) return [`outside live page: ${r.top}–${r.bottom} vs ${live.top}–${live.bottom}`]
    const pts = [
      [r.left + 4, r.top + 4],
      [r.right - 4, r.top + 4],
      [r.left + r.width / 2, r.top + r.height / 2],
      [r.left + 4, r.bottom - 4],
      [r.right - 4, r.bottom - 4],
    ]
    return pts
      .filter(([x, y]) => !li.contains(document.elementFromPoint(x, y)))
      .map(([x, y]) => {
        const el = document.elementFromPoint(x, y)
        return `${Math.round(x)},${Math.round(y)} → ${el?.closest('[data-testid]')?.getAttribute('data-testid') ?? el?.tagName}`
      })
  })
  expect(covered, '那一句整句看得到、沒有被蓋住').toEqual([])

  const restBox = (await rest.boundingBox())!
  const liveBox = (await page.getByTestId('live-page').boundingBox())!
  expect(liveBox.y + liveBox.height, '即時頁的底在休息倒數上方（讓出位置）').toBeLessThanOrEqual(restBox.y + 0.5)
  // 面板裡最後的內容捲得到倒數上方
  await page.getByTestId('live-page').evaluate((el) => el.scrollTo(0, el.scrollHeight))
  const lastLine = page.locator('[data-testid="live-page"] details').last()
  await lastLine.scrollIntoViewIfNeeded()
  const lastBox = (await lastLine.boundingBox())!
  expect(lastBox.y + lastBox.height, '面板最後的內容捲得到倒數上方').toBeLessThanOrEqual(restBox.y)
})

/**
 * ROY-781：進來先按 Start，倒數 3、2、1、GO 之後才開始數；Start 之前和暫停時的動作不算，計時也停。
 * 重播骨架點平常不用按 Start，`&gate=1` 讓它照樣要按（1 倍速：倒數時夾具已經播到第 1 下，之後的下才算）。
 */
test('Start → 倒數 3、2、1、GO 才開始數；暫停時不數、計時停住，繼續後接著數', async ({ page }) => {
  test.setTimeout(120_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await setup(page, { lang: 'zh' })
  await page.goto(`/live/bicep_curl?pose=${encodeURIComponent(FULL_URL)}&speed=1&gate=1`)
  await expect(page.getByTestId('live-start-screen')).toBeVisible()
  await expect(page.getByTestId('live-coach')).toHaveAttribute('data-kind', 'ready')
  await expect(page.getByTestId('live-pause')).toBeDisabled()
  // Start 遮罩不蓋住上排按鈕：還沒按 Start 也打得開齒輪選單（鏡頭開著時以前按不到「鏡頭／範例」和齒輪）
  await page.getByRole('button', { name: '骨架模型設定' }).click()
  await expect(page.getByTestId('live-gear')).toBeVisible()
  await page.getByRole('button', { name: '骨架模型設定' }).click()
  await page.waitForTimeout(1500)
  await expect(page.getByTestId('live-elapsed')).toHaveText('00:00')
  // 倒數：記下每次出現的數字（0＝GO）
  await page.evaluate(() => {
    const w = window as unknown as { counts: string[] }
    w.counts = []
    new MutationObserver(() => {
      const c = document.querySelector('[data-testid="live-countdown"]')?.getAttribute('data-count')
      if (c != null && w.counts.at(-1) !== c) w.counts.push(c)
    }).observe(document.querySelector('[data-testid="live-page"]')!, { subtree: true, childList: true, attributes: true })
  })
  await page.getByTestId('live-start').click()
  await expect(page.getByTestId('live-start-screen')).toHaveCount(0)
  await expect(page.getByTestId('live-countdown')).toHaveAttribute('data-count', '0', { timeout: 6000 })
  expect(await page.evaluate(() => (window as unknown as { counts: string[] }).counts)).toEqual(['3', '2', '1', '0'])
  await expect(page.getByTestId('live-countdown')).toContainText('GO!')
  const cards = page.getByTestId('live-reps').locator('[data-rep]')
  await expect(cards.first()).toBeVisible({ timeout: 20_000 })
  // 暫停：計時和次數都停住
  await page.getByTestId('live-pause').click()
  await expect(page.getByTestId('live-paused')).toBeVisible()
  await expect(page.getByTestId('live-coach')).toHaveAttribute('data-kind', 'paused')
  const [elapsed, n] = [await page.getByTestId('live-elapsed').innerText(), await cards.count()]
  await page.waitForTimeout(2500)
  expect(await page.getByTestId('live-elapsed').innerText()).toBe(elapsed)
  expect(await cards.count()).toBe(n)
  await page.getByTestId('live-pause').click()
  await expect(page.getByTestId('live-paused')).toHaveCount(0)
  // 繼續後接著數：計時從暫停時的值往上走、後面的下照樣計入（小卡變多）
  const clock = (s: string) => s.match(/(\d\d):(\d\d)/)!.slice(1).reduce((m, x) => m * 60 + Number(x), 0)
  await expect.poll(async () => clock(await page.getByTestId('live-elapsed').innerText()), { timeout: 10_000 }).toBeGreaterThan(clock(elapsed))
  await expect.poll(() => cards.count(), { timeout: 30_000 }).toBeGreaterThan(n)
})

/**
 * ROY-781 驗收 1：每一下做完 0.7 秒內跳出次數。量的是整段：這一下的結束點到規則結算（影片時間）＋結算到次數畫出來。
 * Kimmerle 整支 1 倍速重播、補成每秒 30 幀，每下放到底停 1 秒（kimmerlePaused30：最慢的結算方式）。
 * 結算到畫出來＝結算到次數掛進畫面（React 提交，頁面記在 window.__gcRepLatency，開發模式）＋一個 60 Hz 的畫面（17 毫秒）。
 * 不直接拿「下一個畫面」的時間：那段看跑測試的機器，Mac mini 的無頭 Chromium 連空白頁每秒都只畫 14–17 張（一張常隔 67–133 毫秒），
 * 量到的是機器、不是頁面；固定加滿一個 60 Hz 畫面比真的手機（下一個畫面最多等 17 毫秒）還保守。下一個畫面的時間照樣印出來。
 */
const FRAME_MS = 1000 / 60

test('每一下做完 0.7 秒內跳出次數（結束點→結算＋結算→掛進畫面＋一個畫面；每下停在底部 1 秒）', async ({ page }) => {
  test.setTimeout(120_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await setup(page, { lang: 'zh' })
  await page.goto(`/live/bicep_curl?pose=${encodeURIComponent(FAST_URL)}&speed=1`)
  type Lat = { n: number; settleToCommitMs: number; settleToPaintMs: number; repEndToSettleSec: number }
  const read = () => page.evaluate(() => ((window as unknown as { __gcRepLatency?: Lat[] }).__gcRepLatency ?? []).map((x) => ({ ...x })))
  await expect.poll(async () => (await read()).length, { timeout: 90_000 }).toBeGreaterThanOrEqual(10)
  const lats = await read()
  const ms = (x: number) => Math.round(x)
  const totals = lats.map((x) => ms(x.repEndToSettleSec * 1000 + x.settleToCommitMs + FRAME_MS))
  console.log(`[latency] 每一下（毫秒）：${totals.join(', ')}`)
  console.log(`[latency] 拆開（結束點→結算＋結算→掛進畫面＋17）：${lats.map((x) => `${ms(x.repEndToSettleSec * 1000)}+${ms(x.settleToCommitMs)}+17`).join(', ')}`)
  console.log(`[latency] 參考：結算→下一個畫面真的來（看機器）：${lats.map((x) => ms(x.settleToPaintMs)).join(', ')}`)
  expect(totals, '10 下都要量到').toHaveLength(10)
  expect(Math.max(...totals), `每一下（毫秒）：${totals.join(', ')}`).toBeLessThanOrEqual(700)
})

test('3D 小人小視窗：按 ＋／− 改大小、有上下限，重新整理後記得', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await setup(page, { lang: 'zh' })
  await page.goto(LIVE)
  const box = page.getByTestId('live-figure')
  await expect(box).toHaveAttribute('data-size', '150')
  await page.getByTestId('live-figure-bigger').click()
  await expect(box).toHaveAttribute('data-size', '190')
  for (let i = 0; i < 8; i++) if (await page.getByTestId('live-figure-bigger').isEnabled()) await page.getByTestId('live-figure-bigger').click()
  await expect(box).toHaveAttribute('data-size', '380')
  await expect(page.getByTestId('live-figure-bigger')).toBeDisabled()
  // 拖右下角往上：縮小
  const handle = (await page.getByTestId('live-figure-resize').boundingBox())!
  await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2)
  await page.mouse.down()
  await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2 - 100, { steps: 5 })
  await page.mouse.up()
  await expect(box).toHaveAttribute('data-size', '280')
  await page.reload()
  await expect(page.getByTestId('live-figure')).toHaveAttribute('data-size', '280')
})

/**
 * 齒輪選單只列實際有檔的模型（部署版只放 lite＋full，heavy 超過 Workers 單檔 25 MiB）。
 * 這個 worktree 的 public/pose/models 有什麼，選單就列什麼；列出來的每個都要真的下載得到（不是 SPA 的 index.html）。
 */
test('齒輪選單只列 public/pose/models 裡真的有檔的模型', async ({ page }) => {
  const dir = join(import.meta.dirname, '../public/pose/models')
  const files = existsSync(dir) ? readdirSync(dir) : []
  const expected = ['lite', 'full', 'heavy'].filter((m) => files.includes(`pose_landmarker_${m}.task`))
  await setup(page, { lang: 'zh' })
  await page.goto('/live/bicep_curl')
  await page.getByRole('button', { name: '骨架模型設定' }).click()
  const gear = page.getByTestId('live-gear')
  await expect(gear).toBeVisible()
  const listed = (await gear.getByRole('button').allInnerTexts()).map((s) => s.trim()).filter((s) => ['lite', 'full', 'heavy'].includes(s))
  expect(listed, `public/pose/models 有：${files.join(', ') || '（沒有）'}`).toEqual(expected)
  for (const m of listed) {
    const res = await page.request.head(`/pose/models/pose_landmarker_${m}.task`)
    expect(res.ok() && !res.headers()['content-type']?.includes('text/html'), `${m} 要真的有檔`).toBe(true)
  }
})
