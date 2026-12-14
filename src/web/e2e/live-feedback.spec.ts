/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { CUES } from '../src/lib/coach/cues.ts'

/**
 * ROY-796 即時頁回饋改版（Boss 12/14 07:29、07:33，PM 轉達）：
 * - Details 一進來就打開，看得到判斷中、MCP 呼叫狀態、這一下的速度。
 * - 做錯的那一下（規則和模型都說錯；模型沒回照規則）泡泡講「錯在哪＋怎麼改」（cues.ts 的固定句，不寫數字）；做對是短句。
 * - 模型還沒回：不稱讚，泡泡寫「第 N 下：判斷中…」；定案後才稱讚或糾正、才出聲。每一句都帶「第 N 下」，晚到的結果不改別的下。
 * - 做錯時播建議句的預錄語音（public/audio/cue/）；檔不在就不出聲、不報錯。
 * - 暫停：計時停住；組間休息倒數也跟著停，按繼續才接著倒數。
 * 姿勢來源用重播骨架點（開發模式 `?pose=`），每一下問模型的端點用 page.route 假造（同 live.spec.ts）。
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
/** Kimmerle 每一下放到底的時間（秒，規則引擎算的 Rep.end）。 */
const KIMMERLE_REP_ENDS = [3.84, 7.59, 11.09]

/** 前 3 下（都做對），前面墊 1.5 秒站著、後面停在放到底 6 秒。 */
function threeReps() {
  const reps = KIMMERLE.frames.filter((f) => f.t <= 11.1)
  const still = (p: unknown, from: number, sec: number) => Array.from({ length: Math.round(sec * FPS) }, (_, i) => ({ t: from + i / FPS, p }))
  const body = reps.map((f) => ({ ...f, t: f.t + LEAD_SEC }))
  return { w: KIMMERLE.w, h: KIMMERLE.h, fps: FPS, frames: [...still(reps[0].p, 0, LEAD_SEC), ...body, ...still(body.at(-1)!.p, body.at(-1)!.t + 1 / FPS, REST_SEC)] }
}

/** 前 3 下縮成 0.35 倍（3 下規則都說「下放太快」，其他項通過），每一下放到底停 2 秒（同 live.spec.ts 的 fastThreeFixture）。 */
function fastThree() {
  const [K, HOLD, DT] = [0.35, 2, 1 / 30]
  const src = KIMMERLE.frames.filter((f) => f.t <= 11.1)
  const frames: Frame[] = Array.from({ length: Math.round(LEAD_SEC * FPS) }, (_, i) => ({ t: i / FPS, p: src[0].p }))
  let [shift, next] = [LEAD_SEC, 0]
  for (const f of src) {
    const t = shift + f.t * K
    frames.push({ ...f, t })
    if (next < 3 && f.t >= KIMMERLE_REP_ENDS[next]) {
      for (let k = 1; k <= Math.round(HOLD / DT); k++) frames.push({ t: t + k * DT, p: f.p })
      shift += HOLD
      next++
    }
  }
  const last = frames.at(-1)!
  const tail = Array.from({ length: Math.round(REST_SEC * FPS) }, (_, i) => ({ t: last.t + (i + 1) / FPS, p: last.p }))
  return { w: KIMMERLE.w, h: KIMMERLE.h, fps: 30, frames: [...frames, ...tail] }
}

/** 整支 Kimmerle（10 下）前面墊 1.5 秒（Start 倒數、暫停都吃掉一段之後還有下可以數）。 */
function full() {
  const lead = Array.from({ length: Math.round(LEAD_SEC * FPS) }, (_, i) => ({ t: i / FPS, p: KIMMERLE.frames[0].p }))
  return { w: KIMMERLE.w, h: KIMMERLE.h, fps: FPS, frames: [...lead, ...KIMMERLE.frames.map((f) => ({ ...f, t: f.t + LEAD_SEC }))] }
}

const THREE_URL = '/__e2e__/fb-3reps.json'
const FAST3_URL = '/__e2e__/fb-fast3.json'
const FULL_URL = '/__e2e__/fb-full.json'
const LIVE = `/live/bicep_curl?pose=${encodeURIComponent(THREE_URL)}&speed=2`
const FAST3 = `/live/bicep_curl?pose=${encodeURIComponent(FAST3_URL)}&speed=1&idle=30`

async function setup(page: Page, settings: Record<string, unknown>) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route(`**${THREE_URL}`, (route) => route.fulfill({ json: threeReps() }))
  await page.route(`**${FAST3_URL}`, (route) => route.fulfill({ json: fastThree() }))
  await page.route(`**${FULL_URL}`, (route) => route.fulfill({ json: full() }))
  await page.addInitScript((s) => {
    for (const [k, v] of Object.entries(s)) localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
  }, settings)
  return { errors }
}

type RuleIn = { rule_id: string; value: number | null; flagged: boolean }
type MetaIn = { set_key: string; exercise: string; rep: number; rules: RuleIn[] }
type Sent = { meta: MetaIn; repliedAt?: number }
type Reply = { status: number; body?: unknown; wait?: Promise<void> }

/** 從 multipart 的 body 撈出 meta（JSON）。 */
function metaOf(body: Buffer): MetaIn {
  const s = body.toString('latin1')
  const i = s.indexOf('name="meta"')
  const start = s.indexOf('\r\n\r\n', i) + 4
  return JSON.parse(Buffer.from(s.slice(start, s.indexOf('\r\n--', start)), 'latin1').toString('utf8')) as MetaIn
}

/** 假造 `POST /api/live/reps`：照 reply 回（wait：等這個 Promise 好了才回）。 */
async function liveReps(page: Page, reply: (meta: MetaIn) => Reply) {
  const sent: Sent[] = []
  await page.route('**/api/live/reps', async (route) => {
    const meta = metaOf(route.request().postDataBuffer() ?? Buffer.alloc(0))
    const entry: Sent = { meta }
    sent.push(entry)
    const r = reply(meta)
    if (r.wait) await r.wait
    await route.fulfill({ status: r.status, json: r.body ?? { error: { code: 'busy', message: 'busy' } } }).catch(() => {})
    entry.repliedAt = Date.now()
  })
  return sent
}

const BICEP_RULES: Record<string, { feature: string; op: '>' | '<'; threshold: number; unit: 'deg' | 'sec'; label: string }> = {
  upper_arm_swing: { feature: 'upper_arm_range_deg', op: '>', threshold: 35, unit: 'deg', label: 'Upper arm swing' },
  trunk_swing: { feature: 'trunk_swing_deg', op: '>', threshold: 10, unit: 'deg', label: 'Trunk swing' },
  eccentric_fast: { feature: 'eccentric_sec', op: '<', threshold: 0.8, unit: 'sec', label: 'Eccentric fast' },
}

/** 合合約的 LiveRepResult（同 live.spec.ts）：modelFix 決定模型說不說要改；和規則一樣＝agree，不一樣＝disagree。 */
function liveRepResult(meta: MetaIn, modelFix: (r: RuleIn) => boolean) {
  const frames = ['bottom', 'mid', 'top'].map((role) => `rep${meta.rep}_${role}`)
  const checks = meta.rules.map((r) => {
    const s = BICEP_RULES[r.rule_id]
    const holds = r.value === null ? null : s.op === '>' ? r.value > s.threshold : r.value < s.threshold
    const fix = modelFix(r)
    const agree = fix === r.flagged
    const p = fix ? { none: 0.05, slight: 0.05, large: 0.9, cannot_tell: 0 } : { none: 0.9, slight: 0.05, large: 0.05, cannot_tell: 0 }
    return {
      check_id: `r${meta.rep}:${r.rule_id}`,
      rep: meta.rep,
      rule_id: r.rule_id,
      label: s.label,
      rule: {
        feature: s.feature,
        op: s.op,
        threshold: s.threshold,
        value: holds === null || holds === r.flagged ? r.value : null,
        unit: s.unit,
        value_status: 'proposed',
        flagged: r.flagged,
        triggered_by: r.flagged ? 'primary' : null,
        null_reason: null,
      },
      model: {
        provider: 'unknown',
        model: 'typesafe/jev-1.14-20261014',
        question_id: r.rule_id,
        question_text: r.rule_id,
        choice: fix ? 'large' : 'none',
        probabilities: p,
        probability: p.large,
        threshold_yes: 0.7,
        threshold_no: 0.3,
        verdict: fix ? 'yes' : 'no',
        judgeable: true,
        used_frames: frames,
      },
      cross_check: agree ? { status: 'agree', reason_code: null, can_say: true } : { status: 'disagree', reason_code: 'rule_model_disagree', can_say: false },
      outcome: agree ? (r.flagged ? 'fix' : 'ok') : 'undecidable',
      source: null,
      keyframes: frames,
    }
  })
  const n = checks.filter((c) => c.outcome === 'fix').length
  return {
    set_key: meta.set_key.toLowerCase(),
    rep: meta.rep,
    status: n ? 'fix' : 'ok',
    n_issues: n,
    checks,
    model: { model: 'typesafe/jev-1.14-20261014', judgeable: true, reason: null, latency_ms: 281 },
    timing: { model_ms: 281, verifier_ms: 3, total_ms: 302 },
    rule_source: 'browser',
  }
}

type Log = { texts: string[]; kinds: string[]; pops: string[]; popPraise: string[] }

/** 在頁面裡記下泡泡每次換的句子、種類、中央次數（第幾下:顏色）與它下面的稱讚字。 */
async function record(page: Page) {
  await page.getByTestId('live-coach').waitFor()
  await page.evaluate(() => {
    const w = window as unknown as { fbLog: Log }
    const log: Log = (w.fbLog = { texts: [], kinds: [], pops: [], popPraise: [] })
    const push = (xs: string[], x: string) => xs.at(-1) !== x && xs.push(x)
    const note = () => {
      const coach = document.querySelector('[data-testid="live-coach"]')
      const text = coach?.querySelector('[data-testid="coach-text"]')?.textContent
      if (text) push(log.texts, text)
      if (coach) push(log.kinds, coach.getAttribute('data-kind') ?? '')
      const pop = document.querySelector('[data-testid="live-rep-pop"]')
      if (pop) {
        push(log.pops, `${pop.getAttribute('data-rep')}:${pop.getAttribute('data-tone')}`)
        const word = pop.textContent?.replace(/^\d+/, '').trim()
        if (word) push(log.popPraise, `${pop.getAttribute('data-rep')}:${pop.getAttribute('data-tone')}:${word}`)
      }
    }
    note()
    new MutationObserver(note).observe(document.querySelector('[data-testid="live-page"]')!, { subtree: true, childList: true, attributes: true, characterData: true })
  })
  return () => page.evaluate(() => (window as unknown as { fbLog: Log }).fbLog)
}

type AudioLog = { what: string; name?: string; state: string }[]
const audioLog = (page: Page) =>
  page.evaluate(() => ((window as unknown as { __gcLiveAudio?: { log: AudioLog } }).__gcLiveAudio?.log ?? []).map((e) => ({ what: e.what, name: e.name, state: e.state })))

/** 點一下面板（不是按鈕）讓瀏覽器放行聲音，等 AudioContext 真的開了。 */
async function unlockAudio(page: Page) {
  await page.getByTestId('live-score').click()
  await expect.poll(async () => (await audioLog(page)).some((e) => e.what === 'unlock' || e.state === 'running'), { timeout: 10_000 }).toBe(true)
}

/** 0.2 秒靜音的 WAV（16-bit、8 kHz、單聲道）：瀏覽器解得開，當作預錄的語音檔。 */
function wav(): Buffer {
  const n = 1600
  const b = Buffer.alloc(44 + n * 2)
  b.write('RIFF', 0)
  b.writeUInt32LE(36 + n * 2, 4)
  b.write('WAVEfmt ', 8)
  b.writeUInt32LE(16, 16)
  b.writeUInt16LE(1, 20)
  b.writeUInt16LE(1, 22)
  b.writeUInt32LE(8000, 24)
  b.writeUInt32LE(16000, 28)
  b.writeUInt16LE(2, 32)
  b.writeUInt16LE(16, 34)
  b.write('data', 36)
  b.writeUInt32LE(n * 2, 40)
  return b
}

const card = (page: Page, n: number) => page.locator(`[data-testid="live-reps"] [data-rep="${n}"]`)
const PRAISE_ZH = /^第 (\d+) 下：(漂亮|很穩|就是這樣|標準|保持住|節奏很好)$/
const advice = (s: string) => s.replace(/^第 \d+ 下：/, '')

test('a：Details 一進來就是打開的，數據看得到（角度、這一下的速度）', async ({ page }, info) => {
  test.setTimeout(90_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await setup(page, { lang: 'zh' })
  await page.goto(LIVE)
  const details = page.getByTestId('live-page').locator('details')
  await expect(details).toHaveAttribute('open', '')
  await expect(details.getByText('手肘角度').first()).toBeVisible()
  await expect(page.getByTestId('live-reps').locator('[data-rep]')).toHaveCount(1, { timeout: 45_000 })
  await expect(page.getByTestId('live-status-tempo')).toBeVisible()
  await expect(page.getByTestId('live-status-tempo')).toHaveText(/^第 1 下：舉起 \d+\.\d 秒、下放 \d+\.\d 秒$/)
  await page.screenshot({ path: info.outputPath('details-open.png') })
  // 收得起來：收起來之後不會自己又打開（這一頁裡記得使用者的選擇）
  await details.locator('summary').click()
  await expect(details).not.toHaveAttribute('open', '')
  await expect(page.getByTestId('live-reps').locator('[data-rep]')).toHaveCount(2, { timeout: 45_000 })
  await expect(details).not.toHaveAttribute('open', '')
})

test('b、e：兩邊都說錯的那一下講「錯在哪＋怎麼改」（cues.ts、沒有數字）並念建議句；做對是短句', async ({ page }, info) => {
  test.setTimeout(120_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { errors } = await setup(page, { lang: 'zh', consentCloud: true })
  const cueReqs: string[] = []
  await page.route('**/audio/cue/**', (route) => {
    cueReqs.push(new URL(route.request().url()).pathname)
    return route.fulfill({ body: wav(), contentType: 'audio/wav' })
  })
  // 第 1 下：規則和模型都說「下放太快」（agree）→ 要改；第 2、3 下：模型說對（disagree）→ 綠、稱讚
  await liveReps(page, (meta) => ({ status: 200, body: liveRepResult(meta, (r) => meta.rep === 1 && r.flagged) }))
  await page.goto(`${FAST3}&judgeWait=8000`)
  const log = await record(page)
  await unlockAudio(page)
  // 等第 3 下定案（「第 3 下：判斷中…」不算，審查 P2-2）
  await expect.poll(async () => (await log()).texts.some((s) => s.startsWith('第 3 下：') && !s.endsWith('判斷中…')), { timeout: 60_000 }).toBe(true)
  const { texts, pops } = await log()
  const fix = texts.find((s) => s.startsWith('第 1 下：') && !s.endsWith('判斷中…'))!
  const cue = (CUES.bicep_curl.slow_lower as unknown as { live: { zh: string } }).live.zh
  expect(fix, `做錯那一下（全部：${texts.join(' | ')}）`).toBe(`第 1 下：${cue}`)
  expect(advice(fix), '建議句裡沒有數字').toMatch(/^[^0-9０-９°]+$/)
  expect(texts.filter((s) => /^第 [23] 下：/.test(s) && !s.endsWith('判斷中…')), '做對：短句').toEqual([expect.stringMatching(PRAISE_ZH), expect.stringMatching(PRAISE_ZH)])
  expect(pops).toContain('1:fix')
  // 語音：做錯那一下試著播這條規則的建議句（public/audio/cue/zh/<動作>.<規則>.mp3），做對播稱讚詞
  expect(cueReqs).toContain('/audio/cue/zh/bicep_curl.slow_lower.mp3')
  await expect.poll(async () => (await audioLog(page)).filter((e) => e.what === 'voice').map((e) => e.name), { timeout: 10_000 }).toEqual(['cue:zh/bicep_curl.slow_lower', 'Good', 'Good'])
  await page.screenshot({ path: info.outputPath('coach-fix-advice.png') })
  expect(errors).toEqual([])
})

test('A、C：模型還沒回時泡泡是「第 N 下：判斷中…」、不稱讚不出聲；Details 看得到判斷中和 MCP 呼叫狀態；定案後才稱讚', async ({ page }, info) => {
  test.setTimeout(120_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await setup(page, { lang: 'zh', consentCloud: true })
  let release = () => {}
  const gate = new Promise<void>((ok) => (release = ok))
  const sent = await liveReps(page, (meta) => ({ status: 200, body: liveRepResult(meta, () => false), wait: meta.rep === 1 ? gate : undefined }))
  // 1 倍速：兩下隔約 3.7 秒，第 2 下結算前看得完第 1 下等待中的樣子
  await page.goto(`/live/bicep_curl?pose=${encodeURIComponent(THREE_URL)}&speed=1&judgeWait=8000`)
  const log = await record(page)
  await unlockAudio(page)
  await expect.poll(() => sent.length, { timeout: 60_000 }).toBeGreaterThanOrEqual(1)
  const coach = page.getByTestId('live-coach')
  await expect(coach).toHaveAttribute('data-kind', 'judging')
  await expect(coach.getByTestId('coach-text')).toHaveText('第 1 下：判斷中…')
  await expect(page.getByTestId('live-rep-pop')).toHaveAttribute('data-tone', 'pending')
  await expect(page.getByTestId('live-status-judging')).toHaveText('第 1 下判斷中…')
  await expect(page.getByTestId('live-status-mcp')).toContainText('問了 1 下')
  await expect(page.getByTestId('live-status-tempo')).toHaveText(/^第 1 下：舉起 \d+\.\d 秒、下放 \d+\.\d 秒$/)
  await page.screenshot({ path: info.outputPath('judging.png') })
  const before = await log()
  expect(before.texts.filter((s) => PRAISE_ZH.test(s)), `定案前不稱讚（全部：${before.texts.join(' | ')}）`).toEqual([])
  expect(before.popPraise, '定案前中央次數下面沒有 Good/Nice').toEqual([])
  expect((await audioLog(page)).filter((e) => e.what === 'voice'), '定案前不出聲').toEqual([])

  release()
  await expect.poll(async () => (await log()).texts.find((s) => PRAISE_ZH.test(s)), { timeout: 10_000 }).toMatch(/^第 1 下：/)
  await expect.poll(async () => (await audioLog(page)).filter((e) => e.what === 'voice').map((e) => e.name)[0], { timeout: 10_000 }).toBe('Good')
  await expect(page.getByTestId('live-status-mcp')).toContainText(/已回 [12] 下/)
  await expect(card(page, 1)).toHaveAttribute('data-judge-source', 'model')
  const { texts } = await log()
  expect(texts.indexOf('第 1 下：判斷中…'), '先判斷中、後稱讚').toBeLessThan(texts.findIndex((s) => PRAISE_ZH.test(s)))
})

test('B：每一句都帶第幾下；晚到的結果只管它自己那一下（第 1 下逾時照規則，晚到的「對」不改第 1 下、也不蓋第 2 下）', async ({ page }) => {
  test.setTimeout(120_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { errors } = await setup(page, { lang: 'zh', consentCloud: true })
  // 第 1 下卡住到第 2 下回了才放行，而且說「對」（被採用的話第 1 下會變綠）；第 2、3 下馬上回、兩邊都說錯
  let release = () => {}
  const gate = new Promise<void>((ok) => (release = ok))
  const sent = await liveReps(page, (meta) =>
    meta.rep === 1 ? { status: 200, body: liveRepResult(meta, () => false), wait: gate } : { status: 200, body: liveRepResult(meta, (r) => r.flagged) },
  )
  await page.goto(`${FAST3}&judgeWait=1500`)
  const log = await record(page)
  await expect.poll(() => sent.find((s) => s.meta.rep === 2)?.repliedAt, { timeout: 60_000 }).toBeDefined()
  await expect(card(page, 2)).toHaveAttribute('data-judge-source', 'model', { timeout: 10_000 })
  const mid = (await log()).texts
  release()
  await expect.poll(() => sent.find((s) => s.meta.rep === 1)?.repliedAt, { timeout: 10_000 }).toBeDefined()
  await expect.poll(async () => (await log()).texts.some((s) => s.startsWith('第 3 下：') && !s.endsWith('判斷中…')), { timeout: 60_000 }).toBe(true)
  await page.waitForTimeout(500)
  const { texts, pops } = await log()
  const said = texts.filter((s) => !s.endsWith('判斷中…') && /^第 \d+ 下：/.test(s))
  expect(said.map((s) => s.match(/^第 (\d+) 下/)![1]), `每一句都帶第幾下，照下數各一句（全部：${texts.join(' | ')}）`).toEqual(['1', '2', '3'])
  expect(said[0], '第 1 下逾時照規則：要改').toBe(`第 1 下：${(CUES.bicep_curl.slow_lower as unknown as { live: { zh: string } }).live.zh}`)
  expect(texts.slice(mid.length).filter((s) => s.startsWith('第 1 下')), '晚到的結果不再講第 1 下').toEqual([])
  expect(pops.filter((p) => p === '1:ok'), '第 1 下從來沒變綠').toEqual([])
  await expect(card(page, 1)).toHaveAttribute('data-judge-source', 'rule-timeout')
  await expect(card(page, 1).locator('[data-status="fix"]')).toHaveCount(1)
  for (const n of [1, 2, 3]) {
    const [settled, judged] = await Promise.all([card(page, n).getAttribute('data-settled-at'), card(page, n).getAttribute('data-judged-at')])
    expect(Number(judged), `第 ${n} 下定案時間在結算之後`).toBeGreaterThanOrEqual(Number(settled))
  }
  expect(errors).toEqual([])
})

/**
 * 自己製造缺檔（不靠 repo 裡剛好沒有 mp3；12/14 起 public/audio/cue 已經錄好了），兩種缺法：
 * - 404：伺服器說沒有。瀏覽器自己會在 console 印一行「Failed to load resource: … 404」（任何 fetch 拿到 404 都會，不是頁面印的）；
 *   斷言 console 的錯誤只有這幾行、而且每一行都是我們故意 404 的建議句檔，頁面自己沒有任何錯誤。
 * - 部署站和 dev server 的實際樣子：沒有的檔回首頁的 HTML（200、text/html，SPA 的 not_found_handling）。這種 console 一行錯誤都不能有。
 */
for (const shape of ['404', 'spa-html'] as const) {
  test(`e：語音檔不在（${shape === '404' ? '404' : '回首頁 HTML'}）時做錯不出聲、不報錯，畫面照常`, async ({ page }) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    const { errors } = await setup(page, { lang: 'en', consentCloud: true })
    const consoleErrors: { text: string; url: string }[] = []
    page.on('console', (m) => m.type() === 'error' && consoleErrors.push({ text: m.text(), url: new URL(m.location().url || 'about:blank').pathname }))
    const missing: string[] = []
    await page.route('**/audio/cue/**', (route) => {
      missing.push(new URL(route.request().url()).pathname)
      return shape === '404'
        ? route.fulfill({ status: 404, contentType: 'text/plain', body: 'not found' })
        : route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html><html><body><div id="root"></div></body></html>' })
    })
    await liveReps(page, (meta) => ({ status: 200, body: liveRepResult(meta, (r) => r.flagged) }))
    await page.goto(`${FAST3}&judgeWait=8000`)
    const log = await record(page)
    await unlockAudio(page)
    await expect.poll(async () => (await log()).texts.some((s) => s.startsWith('Rep 1: ') && !s.endsWith('Checking…')), { timeout: 60_000 }).toBe(true)
    expect((await log()).texts).toContain(`Rep 1: ${CUES.bicep_curl.slow_lower.live.en}`)
    expect(missing, '頁面真的去要了那一句的檔（拿到缺檔的回應）').toContain('/audio/cue/en/bicep_curl.slow_lower.mp3')
    await expect.poll(async () => (await audioLog(page)).filter((e) => e.name === 'cue:en/bicep_curl.slow_lower').map((e) => e.what), { timeout: 10_000 }).toEqual(['voice-skip'])
    expect((await audioLog(page)).filter((e) => e.name?.startsWith('cue:') && e.what !== 'voice-skip'), '建議句一次都沒播').toEqual([])
    expect(errors, '頁面沒有丟錯').toEqual([])
    if (shape === '404') {
      const notOurs = consoleErrors.filter((e) => !(/^Failed to load resource: the server responded with a status of 404/.test(e.text) && missing.includes(e.url)))
      expect(notOurs, 'console 只有瀏覽器對故意 404 的建議句檔印的那幾行，沒有別的錯誤').toEqual([])
    } else expect(consoleErrors).toEqual([])
  })
}

test('e2：語音檔在的時候（public/audio/cue 錄好的 mp3），做錯那一下念那一句，只念一次、在那一下定案之後和下一下之前', async ({ page }) => {
  test.setTimeout(120_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { errors } = await setup(page, { lang: 'zh', consentCloud: true })
  const served: { path: string; status: number; type: string | null }[] = []
  page.on('response', (r) => {
    const path = new URL(r.url()).pathname
    if (path.startsWith('/audio/cue/')) served.push({ path, status: r.status(), type: r.headers()['content-type'] ?? null })
  })
  // 只有第 1 下兩邊都說錯（下放太快）；第 2、3 下模型說對（disagree）→ 稱讚
  await liveReps(page, (meta) => ({ status: 200, body: liveRepResult(meta, (r) => meta.rep === 1 && r.flagged) }))
  await page.goto(`${FAST3}&judgeWait=8000`)
  const log = await record(page)
  await unlockAudio(page)
  await expect.poll(async () => (await log()).texts.some((s) => s.startsWith('第 3 下：') && !s.endsWith('判斷中…')), { timeout: 60_000 }).toBe(true)
  // 真的 mp3 從 public/audio/cue 拿到（不是 SPA 的首頁）
  expect(served.find((s) => s.path === '/audio/cue/zh/bicep_curl.slow_lower.mp3')).toMatchObject({ status: 200, type: expect.stringMatching(/^audio\//) })
  type Ev = { at: number; what: string; name?: string }
  const events = await page.evaluate(() => ((window as unknown as { __gcLiveAudio: { log: Ev[] } }).__gcLiveAudio.log).map((e) => ({ at: e.at, what: e.what, name: e.name })))
  const cues = events.filter((e) => e.name?.startsWith('cue:'))
  expect(cues, '整組只念一次建議句，就是第 1 下那條規則的那一句').toEqual([{ at: expect.any(Number), what: 'voice', name: 'cue:zh/bicep_curl.slow_lower' }])
  // 第 2、3 下做對：各有一次稱讚（念了，或第 1 句建議還沒念完所以跳過，審查 P1），跳過的那次一定在建議句念完之前
  const goods = events.filter((e) => e.name === 'Good')
  expect(goods.map((e) => e.what).filter((w) => w === 'voice' || w === 'voice-skip'), '第 2、3 下各一次稱讚').toHaveLength(2)
  const cueSec = await page.evaluate(async () => (await new OfflineAudioContext(1, 1, 44100).decodeAudioData(await (await fetch('/audio/cue/zh/bicep_curl.slow_lower.mp3')).arrayBuffer())).duration)
  for (const g of goods.filter((e) => e.what === 'voice-skip')) expect(g.at, '跳過的稱讚：建議句還在念').toBeLessThan(cues[0].at + cueSec * 1000)
  const [judged1, settled2] = await Promise.all([card(page, 1).getAttribute('data-judged-at'), card(page, 2).getAttribute('data-settled-at')])
  expect(cues[0].at, '在第 1 下定案之後才念').toBeGreaterThanOrEqual(Number(judged1))
  expect(cues[0].at, '在第 2 下結算之前就念了（綁的是第 1 下）').toBeLessThan(Number(settled2))
  expect((await log()).texts).toContain(`第 1 下：${CUES.bicep_curl.slow_lower.live.zh}`)
  expect(errors).toEqual([])
})

/**
 * 同一時間只有一個語音（ROY-796 審查 P1）：建議句長 2–5 秒，一下約 3 秒，模型回應又會浮動，兩次定案可能隔不到一句的長度。
 * 第 1 下模型晚 1.3 秒回、第 2 下馬上回：第 2 下的話開始時，第 1 句還在念。
 * - cue→cue：第 2 下也做錯 → 新的一下優先，先停掉第 1 句再念第 2 句。
 * - cue→praise：第 2 下做對 → 第 1 句建議還沒念完，稱讚詞跳過，不疊上去。
 * 斷言：任兩段播出去的語音，後一段開始時前一段已經念完、或已經停掉（voice-stop）。每段多長從真的 mp3 解出來。
 */
for (const second of ['fix', 'ok'] as const) {
  test(`P1：同一時間只有一個語音（第 1 下模型晚回、第 2 下${second === 'fix' ? '也做錯：停掉第 1 句再念' : '做對：第 1 句沒念完就不念稱讚'}）`, async ({ page }) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    const { errors } = await setup(page, { lang: 'zh', consentCloud: true })
    await liveReps(page, (meta) => ({
      status: 200,
      body: liveRepResult(meta, (r) => (meta.rep === 2 && second === 'ok' ? false : r.flagged)),
      wait: meta.rep === 1 ? new Promise<void>((ok) => setTimeout(ok, 1300)) : undefined,
    }))
    await page.goto(`${FAST3}&judgeWait=8000`)
    const log = await record(page)
    await unlockAudio(page)
    await expect.poll(async () => (await log()).texts.some((s) => s.startsWith('第 3 下：') && !s.endsWith('判斷中…')), { timeout: 60_000 }).toBe(true)
    await page.waitForTimeout(500)
    type Ev = { at: number; what: string; name?: string }
    const events = await page.evaluate(() => ((window as unknown as { __gcLiveAudio: { log: Ev[] } }).__gcLiveAudio.log).map((e) => ({ at: e.at, what: e.what, name: e.name })))
    const played = events.filter((e) => e.what === 'voice')
    // 每段語音多長：從真的 mp3 解出來（和頁面播的是同一個檔）
    const urlOf = (name: string) => (name.startsWith('cue:') ? `/audio/cue/${name.slice(4)}.mp3` : `/audio/voice/${name.toLowerCase()}.mp3`)
    const durations = await page.evaluate(async (urls) => {
      const ctx = new OfflineAudioContext(1, 1, 44100)
      const out: Record<string, number> = {}
      for (const u of urls) out[u] = (await ctx.decodeAudioData(await (await fetch(u)).arrayBuffer())).duration
      return out
    }, [...new Set(played.map((e) => urlOf(e.name!)))])
    const overlaps: string[] = []
    for (let i = 1; i < played.length; i++) {
      const [prev, next] = [played[i - 1], played[i]]
      const end = prev.at + durations[urlOf(prev.name!)] * 1000
      const stopped = events.some((e) => e.what === 'voice-stop' && e.name === prev.name && e.at >= prev.at && e.at <= next.at + 1)
      if (next.at < end - 30 && !stopped) overlaps.push(`${prev.name}@${Math.round(prev.at)}（念到 ${Math.round(end)}）和 ${next.name}@${Math.round(next.at)} 疊在一起`)
    }
    const summary = events.filter((e) => e.what.startsWith('voice')).map((e) => `${e.what}:${e.name}@${Math.round(e.at)}`).join(' ')
    expect(overlaps, `兩段語音不能疊在一起（全部：${summary}）`).toEqual([])
    expect(played[0]?.name, '第 1 下念建議句').toBe('cue:zh/bicep_curl.slow_lower')
    if (second === 'fix') {
      expect(played.filter((e) => e.name?.startsWith('cue:')).length, `三下都做錯：三句建議都念了（${summary}）`).toBe(3)
      expect(events.some((e) => e.what === 'voice-stop'), `第 2 句開始時停掉第 1 句（${summary}）`).toBe(true)
    } else {
      expect(events.some((e) => e.what === 'voice-skip' && e.name === 'Good'), `第 1 句沒念完：第 2 下的稱讚跳過（${summary}）`).toBe(true)
      expect(played.map((e) => e.name), `稱讚沒有播出去（${summary}）`).not.toContain('Good')
    }
    expect(errors).toEqual([])
  })
}

/**
 * 即時頁上點導覽列的 AI 流程（審查 P2-3）：用新分頁開，原分頁留在即時頁，這組做到一半的不會因為切頁被丟掉。
 * 其他頁照舊同分頁。窄螢幕頁首右上角那個入口一樣。
 */
test('c：導覽列的 AI 流程紀錄：即時頁上用新分頁開（還沒拿過 200 進入口頁、拿到 200 進這一組），原分頁留在即時頁；別的頁同分頁', async ({ page, context }, info) => {
  test.setTimeout(90_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await setup(page, { lang: 'zh', consentCloud: true })
  let release = () => {}
  const gate = new Promise<void>((ok) => (release = ok))
  const sent = await liveReps(page, (meta) => ({ status: 200, body: liveRepResult(meta, () => false), wait: meta.rep === 1 ? gate : undefined }))
  await page.goto(`${LIVE}&judgeWait=8000`)
  const nav = page.getByRole('navigation', { name: '主選單' }).getByRole('link', { name: 'AI 流程' })
  const head = page.getByTestId('header-agent-log')
  await expect(nav).toHaveAttribute('href', '/agent-log')
  for (const link of [nav, head]) {
    await expect(link, '即時頁上：新分頁開').toHaveAttribute('target', '_blank')
    await expect(link).toHaveAttribute('rel', /noopener/)
  }
  await expect.poll(() => sent.length, { timeout: 60_000 }).toBeGreaterThanOrEqual(1)
  await expect(nav, '還沒拿到 200：進入口頁').toHaveAttribute('href', '/agent-log')
  release()
  const href = `/agent-log/web-${sent[0].meta.set_key}`
  await expect(nav).toHaveAttribute('href', href, { timeout: 10_000 })
  await expect(head).toHaveAttribute('href', href)
  await page.screenshot({ path: info.outputPath('nav-log-entry-live.png') })
  const liveUrl = page.url()
  const [tab] = await Promise.all([context.waitForEvent('page'), nav.click()])
  await tab.waitForLoadState()
  expect(new URL(tab.url()).pathname, '新分頁是這一組的 log').toBe(href)
  expect(page.url(), '原分頁還在即時頁').toBe(liveUrl)
  await expect(page.getByTestId('live-page')).toBeVisible()
  await tab.close()
  // 回到別的頁：同分頁、進入口頁；入口頁列出剛才那組
  await page.goto('/history')
  await expect(nav).toHaveAttribute('href', '/agent-log')
  for (const link of [nav, head]) await expect(link, '別的頁：同分頁').not.toHaveAttribute('target', /.+/)
  await nav.click()
  await expect(page).toHaveURL(/\/agent-log$/)
  await expect(page.getByTestId('agent-log-home-live')).toHaveAttribute('href', href)
})

test('d：按暫停後 3 秒計時不變、按繼續接著走；組間休息倒數也跟著暫停、繼續', async ({ page }) => {
  test.setTimeout(150_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await setup(page, { lang: 'zh' })
  const secs = (s: string) => s.match(/(\d\d):(\d\d)/)!.slice(1).reduce((m, x) => m * 60 + Number(x), 0)
  // 1. 這組的計時（live-elapsed）：Start 之後數到第 1 下再暫停
  await page.goto(`/live/bicep_curl?pose=${encodeURIComponent(FULL_URL)}&speed=1&gate=1`)
  await page.getByTestId('live-start').click()
  await expect(page.getByTestId('live-reps').locator('[data-rep]').first()).toBeVisible({ timeout: 30_000 })
  const elapsed = page.getByTestId('live-elapsed')
  await page.getByTestId('live-pause').click()
  const atPause = await elapsed.innerText()
  await page.waitForTimeout(3000)
  expect(await elapsed.innerText(), '暫停 3 秒計時不變').toBe(atPause)
  await page.getByTestId('live-pause').click()
  await expect.poll(async () => secs(await elapsed.innerText()), { timeout: 10_000 }).toBeGreaterThan(secs(atPause))

  // 2. 組間休息倒數：一組結束自動開始；即時頁按暫停它也停，按繼續接著倒數
  await page.goto(LIVE)
  const rest = page.getByTestId('rest-timer')
  await expect(rest).toHaveAttribute('data-phase', 'running', { timeout: 60_000 })
  const remaining = page.getByTestId('rest-remaining')
  await page.getByTestId('live-pause').click()
  await expect(rest).toHaveAttribute('data-phase', 'paused')
  const left = await remaining.getAttribute('data-sec')
  await page.waitForTimeout(3000)
  expect(await remaining.getAttribute('data-sec'), '暫停 3 秒休息倒數不變').toBe(left)
  await page.getByTestId('live-pause').click()
  await expect(rest).toHaveAttribute('data-phase', 'running')
  await expect.poll(async () => Number(await remaining.getAttribute('data-sec')), { timeout: 5000 }).toBeLessThan(Number(left))
})
