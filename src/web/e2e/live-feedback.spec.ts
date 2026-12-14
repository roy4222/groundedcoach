/// <reference lib="dom" />
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { CUES, MID, TRENDS, WHY } from '../src/lib/coach/cues.ts'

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

/**
 * ROY-796 A：前 3 下，第 2 下舉的時候上臂往前跑（右肘、右腕繞右肩轉，從起點到到位轉到 50°、到位後 0.65 秒開始轉回去、
 * 結束前轉回 0°）。整條手臂一起轉，手肘角度（主角度）不變，只有上臂和軀幹的夾角變大：做到一半就超過 35° 的門檻。
 */
function armDrift() {
  const fx = threeReps()
  const [S, T, HOLD, BACK] = [3.837 + LEAD_SEC, 5.755 + LEAD_SEC, 6.4 + LEAD_SEC, 7.4 + LEAD_SEC]
  const theta = (t: number) => (t <= S || t >= BACK ? 0 : t < T ? (50 * (t - S)) / (T - S) : t < HOLD ? 50 : 50 * (1 - (t - HOLD) / (BACK - HOLD)))
  const frames = fx.frames.map((f) => {
    const deg = theta(f.t)
    const p = f.p as [number, number, number][] | null
    if (!deg || !p) return f
    const rad = (deg * Math.PI) / 180
    const [cx, cy] = [p[12][0] * fx.w, p[12][1] * fx.h]
    const turn = ([x, y, v]: [number, number, number]): [number, number, number] => {
      const [dx, dy] = [x * fx.w - cx, y * fx.h - cy]
      return [(cx + dx * Math.cos(rad) - dy * Math.sin(rad)) / fx.w, (cy + dx * Math.sin(rad) + dy * Math.cos(rad)) / fx.h, v]
    }
    const q = p.slice()
    q[14] = turn(p[14])
    q[16] = turn(p[16])
    return { ...f, p: q }
  })
  return { ...fx, frames }
}

/**
 * ROY-796 C：Kimmerle 第 2–4 下，下放那段越壓越短（1.0、0.72、0.62 倍：約 1.8 → 1.3 → 0.9 秒，都還慢過 0.8 秒的門檻），
 * 前面站 1.5 秒、後面停 6 秒。三下都做對，最近三下越放越快。
 */
function fasterLower() {
  const reps: [number, number, number, number][] = [
    [3.837, 5.755, 7.59, 1],
    [7.59, 9.342, 11.094, 0.72],
    [11.094, 13.179, 14.681, 0.62],
  ]
  const at = (t: number) => KIMMERLE.frames.reduce((a, b) => (Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a))
  const frames: Frame[] = Array.from({ length: Math.round(LEAD_SEC * FPS) }, (_, i) => ({ t: i / FPS, p: at(reps[0][0]).p }))
  let cursor = LEAD_SEC
  for (const [s, top, e, k] of reps) {
    for (const f of KIMMERLE.frames.filter((x) => x.t >= s && x.t < e)) frames.push({ ...f, t: cursor + (f.t <= top ? f.t - s : top - s + (f.t - top) * k) })
    cursor += top - s + (e - top) * k
  }
  const last = frames.at(-1)!
  const tail = Array.from({ length: Math.round(REST_SEC * FPS) }, (_, i) => ({ t: last.t + (i + 1) / FPS, p: last.p }))
  return { w: KIMMERLE.w, h: KIMMERLE.h, fps: FPS, frames: [...frames, ...tail] }
}

const THREE_URL = '/__e2e__/fb-3reps.json'
const FAST3_URL = '/__e2e__/fb-fast3.json'
const FULL_URL = '/__e2e__/fb-full.json'
const DRIFT_URL = '/__e2e__/fb-drift.json'
const FASTER_URL = '/__e2e__/fb-faster.json'
const LIVE = `/live/bicep_curl?pose=${encodeURIComponent(THREE_URL)}&speed=2`
const FAST3 = `/live/bicep_curl?pose=${encodeURIComponent(FAST3_URL)}&speed=1&idle=30`

async function setup(page: Page, settings: Record<string, unknown>) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route(`**${THREE_URL}`, (route) => route.fulfill({ json: threeReps() }))
  await page.route(`**${FAST3_URL}`, (route) => route.fulfill({ json: fastThree() }))
  await page.route(`**${FULL_URL}`, (route) => route.fulfill({ json: full() }))
  await page.route(`**${DRIFT_URL}`, (route) => route.fulfill({ json: armDrift() }))
  await page.route(`**${FASTER_URL}`, (route) => route.fulfill({ json: fasterLower() }))
  await page.addInitScript((s) => {
    for (const [k, v] of Object.entries(s)) localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
  }, settings)
  return { errors }
}

type RuleIn = { rule_id: string; value: number | null; flagged: boolean }
/** phase（ROY-796 第 2 個 PR）：peak＝到位先送幀（沒有 rules）；final＝結算時只送 meta＋規則；不給＝整包。 */
type MetaIn = { set_key: string; exercise: string; rep: number; rules?: RuleIn[]; phase?: 'peak' | 'final' }
/** names：multipart 的 part 名（meta、bottom、mid、top） */
type Sent = { meta: MetaIn; names: string[]; at: number; repliedAt?: number }
type Reply = { status: number; body?: unknown; wait?: Promise<void> }

/** 從 multipart 的 body 撈出 meta（JSON）和每個 part 的名字。 */
function parse(body: Buffer): { meta: MetaIn; names: string[] } {
  const s = body.toString('latin1')
  const i = s.indexOf('name="meta"')
  const start = s.indexOf('\r\n\r\n', i) + 4
  const meta = JSON.parse(Buffer.from(s.slice(start, s.indexOf('\r\n--', start)), 'latin1').toString('utf8')) as MetaIn
  return { meta, names: [...s.matchAll(/Content-Disposition: form-data; name="(\w+)"/g)].map((m) => m[1]) }
}

/** phase peak 的 200（合約的 LiveRepPeak）：模型看得到、沒有 checks。 */
const livePeak = (meta: MetaIn) => ({
  set_key: meta.set_key.toLowerCase(),
  rep: meta.rep,
  phase: 'peak',
  model: { model: 'typesafe/jev-1.14-20261014', judgeable: true, reason: null, latency_ms: 281 },
  timing: { model_ms: 281, total_ms: 290 },
})

/**
 * 假造 `POST /api/live/reps`：照 reply 回（wait：等這個 Promise 好了才回）。每一個請求都問 reply（peak、final、整包都是），
 * peak 回 200 時 body 換成 LiveRepPeak（reply 給的 LiveRepResult 只給 final、整包用）。
 */
async function liveReps(page: Page, reply: (meta: MetaIn) => Reply) {
  const sent: Sent[] = []
  await page.route('**/api/live/reps', async (route) => {
    const { meta, names } = parse(route.request().postDataBuffer() ?? Buffer.alloc(0))
    const entry: Sent = { meta, names, at: Date.now() }
    sent.push(entry)
    const r = reply(meta)
    if (r.wait) await r.wait
    const body = r.status === 200 && meta.phase === 'peak' ? livePeak(meta) : (r.body ?? { error: { code: 'busy', message: 'busy' } })
    await route.fulfill({ status: r.status, json: body }).catch(() => {})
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
  // peak 沒有 rules：這裡組出來的不會用到（liveReps 換成 LiveRepPeak）
  const checks = (meta.rules ?? []).map((r) => {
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

/**
 * alerts（ROY-796 A）：泡泡下面做到一半的提醒，每次換成 `第幾下:規則:那一下的小卡已經有了沒（before｜after）`，沒有提醒是 `-`。
 */
type Log = { texts: string[]; kinds: string[]; pops: string[]; popPraise: string[]; alerts: string[]; alertTexts: string[] }

/** 在頁面裡記下泡泡每次換的句子、種類、中央次數（第幾下:顏色）與它下面的稱讚字、做到一半的提醒。 */
async function record(page: Page) {
  await page.getByTestId('live-coach').waitFor()
  await page.evaluate(() => {
    const w = window as unknown as { fbLog: Log }
    const log: Log = (w.fbLog = { texts: [], kinds: [], pops: [], popPraise: [], alerts: [], alertTexts: [] })
    const push = (xs: string[], x: string) => xs.at(-1) !== x && xs.push(x)
    const note = () => {
      const coach = document.querySelector('[data-testid="live-coach"]')
      const text = coach?.querySelector('[data-testid="coach-text"]')?.textContent
      if (text) push(log.texts, text)
      if (coach) push(log.kinds, coach.getAttribute('data-kind') ?? '')
      const alert = document.querySelector('[data-testid="live-mid-alert"]')
      const rep = alert?.getAttribute('data-rep')
      const hasCard = rep != null && document.querySelector(`[data-testid="live-reps"] [data-rep="${rep}"]`) !== null
      push(log.alerts, alert ? `${rep}:${alert.getAttribute('data-rule')}:${hasCard ? 'after' : 'before'}` : '-')
      if (alert?.textContent) push(log.alertTexts, alert.textContent.trim())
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
 * 確定會重疊、不靠實際時間（第 2 輪審查：以前第 1 下固定晚 1.3 秒，機器忙時偶發紅）：
 * 第 1 下（peak、final 都是）卡住，等第 2 下的 final 到了才放行；第 2 下的 final 等頁面上第 1 下定案了才馬上回。
 * 所以第 2 下的話一定緊接在第 1 句開始之後（第 1 句還在念）。
 * - cue→cue：第 2 下也做錯 → 新的一下優先，先停掉第 1 句再念第 2 句。
 * - cue→praise：第 2 下做對 → 第 1 句建議還沒念完，稱讚詞跳過，不疊上去。
 * 斷言：任兩段播出去的語音，後一段開始時前一段已經念完、或已經停掉（voice-stop）。每段多長從真的 mp3 解出來。
 */
for (const second of ['fix', 'ok'] as const) {
  test(`P1：同一時間只有一個語音（第 1 下等第 2 下送出才回、第 2 下${second === 'fix' ? '也做錯：停掉第 1 句再念' : '做對：第 1 句沒念完就不念稱讚'}）`, async ({ page }) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    const { errors } = await setup(page, { lang: 'zh', consentCloud: true })
    let openRep1 = () => {}
    const rep1 = new Promise<void>((ok) => (openRep1 = ok))
    const rep1Judged = () =>
      page
        .waitForFunction(() => document.querySelector('[data-testid="live-reps"] [data-rep="1"]')?.hasAttribute('data-judged-at') ?? false, null, { timeout: 30_000 })
        .then(() => {})
    await liveReps(page, (meta) => {
      const body = liveRepResult(meta, (r) => (meta.rep === 2 && second === 'ok' ? false : r.flagged))
      if (meta.rep === 1) return { status: 200, body, wait: rep1 }
      if (meta.rep === 2 && meta.phase !== 'peak') {
        openRep1()
        return { status: 200, body, wait: rep1Judged() }
      }
      return { status: 200, body }
    })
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
    // 確定有重疊的情況：第 2 下的那句（或跳過的稱讚）在第 1 句念完之前
    const firstEnd = played[0].at + durations[urlOf(played[0].name!)] * 1000
    const secondAt = events.find((e) => e.at > played[0].at && (e.what === 'voice' || (e.what === 'voice-skip' && e.name === 'Good')))?.at
    expect(secondAt, `第 2 下的話在第 1 句念完之前（${summary}）`).toBeLessThan(firstEnd)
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

// ---------------------------------------------------------------- ROY-796 第 2 個 PR

/** 第 n 下小卡的 data-peak-sent-at、data-settled-at、data-judged-at（頁面的 performance.now，毫秒）與定案依據 */
async function cardTimes(page: Page, n: number) {
  const c = card(page, n)
  const num = async (k: string) => {
    const v = await c.getAttribute(k)
    return v === null ? null : Number(v)
  }
  return { peak: await num('data-peak-sent-at'), settled: (await num('data-settled-at'))!, judged: (await num('data-judged-at'))!, source: await c.getAttribute('data-judge-source') }
}

/**
 * B（PM 12/14 07:45）：到位就先送幀，模型在使用者放下時就開始判斷，結算後一下子就定案。
 * 假後端的模型固定 600 ms：peak 收到後 600 ms 才回；final 等同一下的 peak 回了才回（同後端：final 等已收到、還在問的 peak）；
 * 整包（不送 peak，`?peak=0`）收到後 600 ms 才回。Kimmerle 1 倍速：到位到結算約 1.4–2.4 秒，peak 早就回來了。
 * 斷言：送 peak 時每一下結算→定案 < 300 ms、依據是模型、peak 在結算之前送出；不送 peak 時每一下結算→定案 ≥ 600 ms。
 */
test('B：到位先送幀（peak）：模型 600 ms，結算→定案 < 300 ms；不送 peak（?peak=0）≥ 600 ms', async ({ page }) => {
  test.setTimeout(180_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { errors } = await setup(page, { lang: 'zh', consentCloud: true })
  const MODEL_MS = 600
  const sleep = (ms: number) => new Promise<void>((ok) => setTimeout(ok, ms))
  const peaks = new Map<string, Promise<void>>()
  const sent = await liveReps(page, (meta) => {
    const key = `${meta.set_key}:${meta.rep}`
    const body = liveRepResult(meta, () => false)
    if (meta.phase === 'peak') {
      const done = sleep(MODEL_MS)
      peaks.set(key, done)
      return { status: 200, body, wait: done }
    }
    return { status: 200, body, wait: meta.phase === 'final' ? (peaks.get(key) ?? Promise.resolve()) : sleep(MODEL_MS) }
  })
  const run = async (peak: boolean) => {
    await page.goto(`/live/bicep_curl?pose=${encodeURIComponent(THREE_URL)}&speed=1&judgeWait=8000${peak ? '' : '&peak=0'}`)
    await expect(card(page, 3)).toHaveAttribute('data-judged-at', /\d/, { timeout: 60_000 })
    return Promise.all([1, 2, 3].map((n) => cardTimes(page, n)))
  }
  const fast = await run(true)
  const withPeak = sent.splice(0)
  const slow = await run(false)
  const ms = (xs: Awaited<ReturnType<typeof cardTimes>>[]) => xs.map((x) => Math.round(x.judged - x.settled))
  console.log(`[peak] 送 peak：結算→定案（毫秒）${ms(fast).join(', ')}；peak 比結算早送（毫秒）${fast.map((x) => Math.round(x.settled - x.peak!)).join(', ')}`)
  console.log(`[peak] 不送 peak：結算→定案（毫秒）${ms(slow).join(', ')}`)
  // 送的東西：peak 只有 meta＋已經有的 bottom、mid；final 只有 meta；不送 peak 時是整包
  expect(withPeak.filter((s) => s.meta.phase === 'peak').map((s) => [s.meta.rep, s.names.join(',')])).toEqual([1, 2, 3].map((n) => [n, 'meta,bottom,mid']))
  expect(withPeak.filter((s) => s.meta.phase === 'final').map((s) => [s.meta.rep, s.names.join(','), s.meta.rules?.length])).toEqual([1, 2, 3].map((n) => [n, 'meta', 3]))
  expect(sent.map((s) => [s.meta.phase ?? 'whole', s.names.join(',')])).toEqual([1, 2, 3].map(() => ['whole', 'meta,bottom,mid,top']))
  for (const [i, x] of fast.entries()) {
    expect(x.source, `送 peak 第 ${i + 1} 下照模型定案`).toBe('model')
    expect(x.peak, `第 ${i + 1} 下 peak 在結算之前送出`).toBeLessThan(x.settled)
    expect(x.judged - x.settled, `送 peak 第 ${i + 1} 下結算→定案`).toBeLessThan(300)
  }
  for (const [i, x] of slow.entries()) {
    expect(x.peak, '不送 peak：小卡沒有 data-peak-sent-at').toBeNull()
    expect(x.judged - x.settled, `不送 peak 第 ${i + 1} 下結算→定案`).toBeGreaterThanOrEqual(MODEL_MS)
  }
  expect(errors).toEqual([])
})

/**
 * A（PM 12/14 07:45）：瀏覽器規則做到一半就看得出來的（彎舉上臂往前跑），一超過門檻就在泡泡下面提醒，不等這一下做完。
 * 只提醒（不扣分、不定案、不出聲）；同一下同一條只提醒一次；做對的那幾下不出現。沒同意送雲端：只看瀏覽器規則。
 */
test('A：做到一半上臂往前跑 → 這一下結算前就提醒（泡泡下面、cues.ts 的短句、不出聲）；同一下不重複；做對的不出現', async ({ page }, info) => {
  test.setTimeout(120_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { errors } = await setup(page, { lang: 'zh' })
  await page.goto(`/live/bicep_curl?pose=${encodeURIComponent(DRIFT_URL)}&speed=1`)
  const log = await record(page)
  await unlockAudio(page)
  await expect(page.getByTestId('live-mid-alert')).toBeVisible({ timeout: 60_000 })
  await page.screenshot({ path: info.outputPath('mid-alert.png') })
  const voiceAtAlert = (await audioLog(page)).filter((e) => e.what === 'voice').length
  await expect.poll(async () => (await log()).texts.some((s) => s.startsWith('第 3 下：')), { timeout: 60_000 }).toBe(true)
  const { alerts, alertTexts, texts } = await log()
  const shown = alerts.filter((a) => a !== '-')
  expect(shown[0], `第 2 下結算前就提醒（全部：${alerts.join(' ')}）`).toBe('2:upper_arm_still:before')
  expect(new Set(shown.map((a) => a.split(':').slice(0, 2).join(':'))), '只有第 2 下的上臂這一條').toEqual(new Set(['2:upper_arm_still']))
  expect(alerts.filter((a) => a === '2:upper_arm_still:before'), '同一下只提醒一次（出現一次就收起來，不再跳出來）').toHaveLength(1)
  expect(alertTexts).toEqual([`第 2 下：${MID.bicep_curl.upper_arm_still!.zh}`])
  expect(alertTexts[0], '提醒沒有數字').toMatch(/^第 2 下：[^0-9０-９°]+$/)
  // 不扣分、不定案：第 2 下的定案照舊等這一下結算（規則說上臂晃太大，要改）
  expect(texts).toContain(`第 2 下：${CUES.bicep_curl.upper_arm_still.live.zh}`)
  expect(texts.filter((s) => /^第 [13] 下：/.test(s)).every((s) => !s.includes('手肘')), '第 1、3 下做對').toBe(true)
  // 提醒不出聲：提醒出現的那一刻沒有多播任何語音（之後念的是第 2 下定案的建議句）
  const voices = (await audioLog(page)).filter((e) => e.what === 'voice')
  expect(voices.slice(0, voiceAtAlert).every((e) => !e.name?.includes('upper_arm_still')), '提醒出現時沒念上臂那句').toBe(true)
  expect(errors).toEqual([])
})

/**
 * C（PM 12/14 07:45）：每一下的速度、幅度（對目標）在細節；整組越放越快時，做對的第 3 下講趨勢句（固定模板、新手版本、沒有數字）；
 * 有傷病的使用者（demo_injured）細節寫「不舒服就停」、這組第一次糾正後面也加；做錯那一下細節寫錯在哪、為什麼、怎麼改。
 */
test('C：越放越快 → 第 3 下講趨勢句、細節有幅度目標與趨勢；有傷病 → 不舒服就停、細節寫為什麼', async ({ page }, info) => {
  test.setTimeout(180_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { errors } = await setup(page, { lang: 'zh' })
  await page.goto(`/live/bicep_curl?pose=${encodeURIComponent(FASTER_URL)}&speed=1&idle=30`)
  const log = await record(page)
  await expect.poll(async () => (await log()).texts.some((s) => s.startsWith('第 3 下：')), { timeout: 60_000 }).toBe(true)
  const { texts, kinds } = await log()
  expect(texts.filter((s) => /^第 \d 下：/.test(s)).at(-1), `全部：${texts.join(' | ')}`).toBe(`第 3 下：${TRENDS.faster.gentle.zh}`)
  expect(kinds).toContain('trend')
  await expect(page.getByTestId('live-trend')).toHaveAttribute('data-trend', 'faster')
  await expect(page.getByTestId('live-trend')).toContainText(TRENDS.faster.gentle.zh)
  await expect(page.getByTestId('live-rep-range')).toHaveText('目標：最小 < 60°、最大 > 150°')
  await expect(page.getByTestId('live-status-tempo')).toHaveText(/^第 3 下：舉起 \d+\.\d 秒、下放 \d+\.\d 秒$/)
  await page.screenshot({ path: info.outputPath('trend.png') })

  // 有傷病（示範使用者 demo_injured）：細節寫不舒服就停；這組第一次糾正（第 1 下下放太快）後面加，第 2 下（長句）不加
  await page.addInitScript(() => localStorage.setItem('gc.settings.userId', JSON.stringify('demo_injured')))
  await page.goto(FAST3)
  const log2 = await record(page)
  await expect(page.getByTestId('live-care')).toHaveText('你有傷病紀錄：不舒服就停', { timeout: 30_000 })
  await expect.poll(async () => (await log2()).texts.some((s) => s.startsWith('第 2 下：')), { timeout: 60_000 }).toBe(true)
  const said = (await log2()).texts.filter((s) => /^第 \d 下：/.test(s))
  expect(said[0]).toBe(`第 1 下：${CUES.bicep_curl.slow_lower.live.zh}。不舒服就停`)
  expect(said.find((s) => s.startsWith('第 2 下：')), '第 2 下不再加').not.toContain('不舒服就停')
  const why = page.getByTestId('live-why')
  await expect(why).toContainText(WHY.bicep_curl.slow_lower!.zh)
  await expect(why).toContainText(CUES.bicep_curl.slow_lower.live.zh)
  await page.screenshot({ path: info.outputPath('care-why.png') })
  expect(errors).toEqual([])
})
