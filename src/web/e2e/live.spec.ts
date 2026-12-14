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

/**
 * 前 3 下的時間縮成 0.35 倍（下放只剩 0.38–0.71 秒，「慢慢放下」門檻 0.8 秒）：3 下規則都說「下放太快」要改，其他項都通過。
 * 前面墊 1.5 秒站著、後面停在放到底 6 秒（ROY-781 第 3a 階段：規則說錯時，模型怎麼說決定顏色）。
 */
function fastThreeFixture() {
  const [K, HOLD, DT] = [0.35, 2, 1 / 30]
  const src = KIMMERLE.frames.filter((f) => f.t <= 11.1)
  // 每一下放到底後停 2 秒：兩下結算隔約 3.3 秒，前一下等模型（最多 1.5 秒）的結果一定在下一下之前出來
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

/**
 * 兩組（ROY-793）：Kimmerle 前 3 下、停在放到底 6 秒（最後一下 4 秒後這組結束、換下一組），再做第 4–6 下、停 6 秒。
 */
function twoSetsFixture() {
  const first = threeRepsFixture().frames
  const set1End = first.at(-1)!.t
  const second = KIMMERLE.frames.filter((f) => f.t > 11.1 && f.t <= 21.6).map((f) => ({ ...f, t: f.t - 11.1 + set1End }))
  const last = second.at(-1)!
  const tail = Array.from({ length: Math.round(REST_SEC * FPS) }, (_, i) => ({ t: last.t + (i + 1) / FPS, p: last.p }))
  return { w: KIMMERLE.w, h: KIMMERLE.h, fps: FPS, frames: [...first, ...second, ...tail] }
}

const POSE_URL = '/__e2e__/pose-3reps.json'
const FULL_URL = '/__e2e__/pose-full.json'
const FAST_URL = '/__e2e__/pose-kimmerle30-paused.json'
const FAST3_URL = '/__e2e__/pose-fast3.json'
const TWO_SETS_URL = '/__e2e__/pose-two-sets.json'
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
  await page.route(`**${FAST3_URL}`, (route) => route.fulfill({ json: fastThreeFixture() }))
  await page.route(`**${TWO_SETS_URL}`, (route) => route.fulfill({ json: twoSetsFixture() }))
  await page.addInitScript((s) => {
    for (const [k, v] of Object.entries(s)) localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
  }, settings)
  return { posts, heavy }
}

type Log = {
  repCounts: number[]
  coachStates: string[]
  countdowns: string[]
  pops: string[]
  kinds: string[]
  /** 中央次數每次變色的時間（頁面的 performance.now）：`第幾下:顏色` */
  popTimes: [string, number][]
  /** Coach G 的反應：`第幾下:good|bad` */
  reactions: string[]
  /** 中央次數每一下規則結算的時間（頁面的 performance.now，data-settled-at） */
  settled: Record<string, number>
  /** 中央次數還是中性（等模型）時，那一下小卡的樣子：`第幾下:中性幾項:對或錯幾項`（ROY-793：不靠輪詢抓 1.5 秒的空檔） */
  waitCards: string[]
  /** 「細節」裡 AI 流程紀錄連結每次的樣子：`current|previous:網址`（ROY-793） */
  links: string[]
}

/**
 * 在頁面裡記下每下小卡數量、AI 教練面板狀態、倒數秒數的每次變化。輪詢會漏掉很快的變化；
 * 機器忙時重播也會變慢，所以斷言都看記下的順序和重播進度（data-now＝最新一幀的秒數），不看牆上時間。
 */
async function record(page: Page) {
  await page.getByTestId('live-reps').waitFor()
  await page.evaluate(() => {
    const w = window as unknown as { liveLog: Log }
    const log: Log = (w.liveLog = { repCounts: [], coachStates: [], countdowns: [], pops: [], kinds: [], popTimes: [], reactions: [], settled: {}, waitCards: [], links: [] })
    const push = <T,>(xs: T[], x: T) => xs.at(-1) !== x && xs.push(x)
    const q = (id: string) => document.querySelector(`[data-testid="${id}"]`)!
    const note = () => {
      push(log.repCounts, q('live-reps').querySelectorAll('[data-rep]').length)
      push(log.coachStates, q('live-coach').getAttribute('data-state')!)
      push(log.countdowns, q('live-hint').getAttribute('data-countdown') ?? '-')
      // ROY-781：中央跳出的次數（第幾下:顏色）、教練那一句的種類
      const pop = document.querySelector('[data-testid="live-rep-pop"]')
      if (pop) {
        const n = pop.getAttribute('data-rep')!
        const p = `${n}:${pop.getAttribute('data-tone')}`
        if (push(log.pops, p)) log.popTimes.push([p, performance.now()])
        log.settled[n] ??= Number(pop.getAttribute('data-settled-at'))
        const c = pop.getAttribute('data-tone') === 'pending' && q('live-reps').querySelector(`[data-rep="${n}"]`)
        if (c) push(log.waitCards, `${n}:${c.querySelectorAll('[data-status="wait"]').length}:${c.querySelectorAll('[data-status="ok"], [data-status="fix"]').length}`)
      }
      const link = document.querySelector('[data-testid="live-agent-log"]')
      if (link) push(log.links, `${link.getAttribute('data-set')}:${link.getAttribute('href')}`)
      push(log.kinds, q('live-coach').getAttribute('data-kind')!)
      const r = q('live-coach').getAttribute('data-reaction')
      if (r) push(log.reactions, `${q('live-coach').getAttribute('data-reaction-rep')}:${r}`)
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

/** pops 記的是每次變色；每一下只留最後的顏色（照第幾下排）。 */
function finalTones(pops: string[]): string[] {
  const last = new Map<number, string>()
  for (const p of pops) last.set(Number(p.split(':')[0]), p)
  return [...last.entries()].sort((a, b) => a[0] - b[0]).map(([, p]) => p)
}

// ---------------------------------------------------------------- ROY-781 第 3a 階段：每一下問決策模型（POST /api/live/reps）

type RuleIn = { rule_id: string; value: number | null; flagged: boolean }
/** phase（ROY-796 第 2 個 PR）：peak＝到位先送幀（沒有 rules）；final＝結算時只送 meta＋規則；不給＝整包。 */
type MetaIn = { set_key: string; exercise: string; rep: number; view?: string | null; rules: RuleIn[]; phase?: 'peak' | 'final' }
type Part = { name: string; filename?: string; type?: string; data: Buffer }
/** repliedAt：假後端回了的時間（Date.now）；還沒回是 undefined */
type Sent = { at: number; meta: MetaIn; names: string[]; images: { name: string; type?: string; bytes: number; w: number; h: number }[]; total: number; repliedAt?: number }
/** delayMs：晚多久回；wait：等這個 Promise 好了才回（測試自己決定什麼時候放行）。 */
type Reply = { status: number; body?: unknown; delayMs?: number; wait?: Promise<void> }

/** 拆 multipart/form-data（瀏覽器的 FormData）：每個 part 的名字、檔名、型別、內容。 */
function multipart(contentType: string, body: Buffer): Part[] {
  const m = /boundary=(?:"([^"]+)"|([^;]+))/i.exec(contentType)
  if (!m) throw new Error(`not multipart: ${contentType}`)
  const delim = Buffer.from(`--${m[1] ?? m[2]}`)
  const parts: Part[] = []
  let i = body.indexOf(delim)
  while (i >= 0) {
    const start = i + delim.length
    if (body.subarray(start, start + 2).toString() === '--') break
    const next = body.indexOf(delim, start)
    if (next < 0) break
    const chunk = body.subarray(start + 2, next - 2)
    const sep = chunk.indexOf('\r\n\r\n')
    const head = chunk.subarray(0, sep).toString('utf8')
    parts.push({
      name: /name="([^"]*)"/.exec(head)?.[1] ?? '',
      filename: /filename="([^"]*)"/.exec(head)?.[1],
      type: /content-type:\s*([^\r\n]+)/i.exec(head)?.[1],
      data: chunk.subarray(sep + 4),
    })
    i = next
  }
  return parts
}

/** JPEG 檔頭的寬高（SOF 標記）；不是 JPEG 回 null。 */
function jpegSize(buf: Buffer): { w: number; h: number } | null {
  if (buf[0] !== 0xff || buf[1] !== 0xd8) return null
  let i = 2
  while (i + 9 < buf.length) {
    if (buf[i] !== 0xff) return null
    const marker = buf[i + 1]
    if (marker === 0xff) {
      i++
      continue
    }
    if (marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker)) return { h: buf.readUInt16BE(i + 5), w: buf.readUInt16BE(i + 7) }
    i += 2 + buf.readUInt16BE(i + 2)
  }
  return null
}

/**
 * 假造 `POST /api/live/reps`：記下每一個請求（meta、每張圖的大小和寬高），照 reply 回。
 * reply 沒給 body 時回後端的錯誤格式（例：404 not_found＝GC_LIVE_JUDGE 沒開）。
 * ROY-796 第 2 個 PR：每一下先送 peak（到位）、結算時送 final；每個請求都問 reply（wait 對同一下的 peak、final 都有效），
 * peak 回 200 時 body 換成 LiveRepPeak（reply 給的 LiveRepResult 只給 final、整包用）。
 */
async function liveReps(page: Page, reply: (meta: MetaIn, i: number) => Reply) {
  const sent: Sent[] = []
  await page.route('**/api/live/reps', async (route) => {
    const req = route.request()
    const body = req.postDataBuffer() ?? Buffer.alloc(0)
    const parts = multipart(req.headers()['content-type'] ?? '', body)
    const meta = JSON.parse(parts.find((p) => p.name === 'meta')?.data.toString('utf8') ?? 'null') as MetaIn
    const images = parts.filter((p) => p.name !== 'meta').map((p) => ({ name: p.name, type: p.type, bytes: p.data.length, ...(jpegSize(p.data) ?? { w: 0, h: 0 }) }))
    const entry: Sent = { at: Date.now(), meta, names: parts.map((p) => p.name), images, total: body.length }
    sent.push(entry)
    const r = reply(meta, sent.length - 1)
    if (r.delayMs) await new Promise((ok) => setTimeout(ok, r.delayMs))
    if (r.wait) await r.wait
    const peak = r.status === 200 && meta.phase === 'peak'
    const json = peak ? livePeak(meta) : (r.body ?? { error: { code: r.status === 404 ? 'not_found' : 'busy', message: 'live judge is off (GC_LIVE_JUDGE)' } })
    await route.fulfill({ status: r.status, json }).catch(() => {}) // 頁面已經關了
    entry.repliedAt = Date.now()
  })
  return sent
}
/** 定案用的請求（final 或整包；不是 peak） */
const judgedReqs = (sent: Sent[]) => sent.filter((s) => s.meta.phase !== 'peak')

/** phase peak 的 200（合約的 LiveRepPeak）：模型看得到、沒有 checks。 */
const livePeak = (meta: MetaIn) => ({
  set_key: meta.set_key.toLowerCase(),
  rep: meta.rep,
  phase: 'peak',
  model: { model: 'typesafe/jev-1.14-20261014', judgeable: true, reason: null, latency_ms: 281 },
  timing: { model_ms: 281, total_ms: 290 },
})

/** 彎舉送的三條後端規則（src/groundedcoach/exercises/bicep_curl/rules.json）。 */
const BICEP_RULES: Record<string, { feature: string; op: '>' | '<'; threshold: number; unit: 'deg' | 'sec'; label: string }> = {
  upper_arm_swing: { feature: 'upper_arm_range_deg', op: '>', threshold: 35, unit: 'deg', label: 'Upper arm swing' },
  trunk_swing: { feature: 'trunk_swing_deg', op: '>', threshold: 10, unit: 'deg', label: 'Trunk swing' },
  eccentric_fast: { feature: 'eccentric_sec', op: '<', threshold: 0.8, unit: 'sec', label: 'Eccentric fast' },
}

/**
 * 照請求的 meta 組一個合合約的 `LiveRepResult`（contracts/src/live_rep.ts）：每條規則一列，modelFix 決定模型說不說要改。
 * 規則和模型一樣＝agree（outcome 照規則）；不一樣＝disagree（outcome undecidable，同後端的查核）。
 * 真的後端不問模型「下放太快」（tempo 規則是 no_model_result）；這裡假造的是前端照 cross_check.status 上色的那段。
 */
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

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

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
    // ROY-781：每一下中央跳出次數（夾具前 3 下都做對＝綠），教練那一句是稱讚。
    // 第 3a 階段：同意過就每一下問決策模型；mock 沒有這個端點（404），第 1 下先中性、退回只看規則，之後這組不再問。
    // 所以每一下看最後的顏色
    const { pops, kinds } = await log()
    expect(finalTones(pops).slice(0, 3), `每一下跳出次數，做對是綠色（全部：${pops.join(' ')}）`).toEqual(['1:ok', '2:ok', '3:ok'])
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
  // ROY-781 第 3a 階段（驗收 f）：沒同意就完全不打每一下問模型的端點
  const judged = await liveReps(page, (meta) => ({ status: 200, body: liveRepResult(meta, () => false) }))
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
  expect(judged, '沒同意：每一下都不問模型').toEqual([])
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
 *
 * ROY-808：兩段的性質不同，斷言分兩層。
 * 結束點→結算是影片時間：重播每一幀都送、不跳幀，跟機器忙不忙無關（量到的每下都是 600 毫秒）。
 * 結算→掛進畫面看機器：同一台機器上同時開 4 個 Chromium 時，偶爾一下多等 100–250 毫秒，不是頁面變慢。
 * - 0.7 秒的產品目標不放寬：每一下的「結束點→結算（照實）＋結算→掛進畫面（取這 10 下的中位數）＋一個畫面」都要 ≤ 700。
 *   頁面真的變慢（每一下結算後多花時間）時中位數跟著變大，照樣紅；只有一兩下被機器拖慢，中位數不動。
 * - 每一下照實加起來（不取中位數）另外要 ≤ 1 秒：只有幾下真的變慢、中位數看不到的情況，超過 1 秒照樣紅。
 *   不用 900：4 個 Chromium 一起跑時照實最慢量過 866 毫秒（600＋250＋17），900 只剩 34 毫秒。
 * - 照實超過 700 的下最多 2 下：中位數最多容忍 4/10 下變慢，固定比例的退化（例：每 3 下有 1 下多 300 毫秒，
 *   照實約 925）會被中位數和 1 秒上限一起放過（審查實測過）；機器雜訊實測一輪最多 2 下超過 700。
 */
const FRAME_MS = 1000 / 60
const LATENCY_TARGET_MS = 700
const LATENCY_WORST_MS = 1000
const LATENCY_OVER_TARGET_MAX = 2

/** 中位數（雙數個取中間兩個的平均）。 */
function median(xs: number[]): number {
  const s = [...xs].sort((a, b) => a - b)
  const m = s.length >> 1
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2
}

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
  const commitMid = median(lats.map((x) => x.settleToCommitMs))
  const typical = lats.map((x) => ms(x.repEndToSettleSec * 1000 + commitMid + FRAME_MS))
  console.log(`[latency] 每一下（毫秒）：${totals.join(', ')}`)
  console.log(`[latency] 拆開（結束點→結算＋結算→掛進畫面＋17）：${lats.map((x) => `${ms(x.repEndToSettleSec * 1000)}+${ms(x.settleToCommitMs)}+17`).join(', ')}`)
  console.log(`[latency] 每一下（結算→掛進畫面取中位數 ${ms(commitMid)}）：${typical.join(', ')}`)
  console.log(`[latency] 參考：結算→下一個畫面真的來（看機器）：${lats.map((x) => ms(x.settleToPaintMs)).join(', ')}`)
  expect(totals, '10 下都要量到').toHaveLength(10)
  expect(Math.max(...typical), `每一下（結算→掛進畫面取中位數 ${ms(commitMid)} 毫秒）：${typical.join(', ')}`).toBeLessThanOrEqual(LATENCY_TARGET_MS)
  expect(Math.max(...totals), `每一下照實（毫秒）：${totals.join(', ')}`).toBeLessThanOrEqual(LATENCY_WORST_MS)
  expect(totals.filter((t) => t > LATENCY_TARGET_MS).length, `照實超過 ${LATENCY_TARGET_MS} 的下（毫秒）：${totals.join(', ')}`).toBeLessThanOrEqual(
    LATENCY_OVER_TARGET_MAX,
  )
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

/**
 * ROY-781 第 3a 階段（12/13 Boss 第 4、5 輪定案）：同意送雲端後，每結算一下就把這一下的 3 張關鍵幀和規則結果送 `POST /api/live/reps`，
 * 次數照樣馬上跳；顏色、分數、Coach G 的反應等模型（最多 1.5 秒）。只有規則和模型都說錯，這一項才算錯。
 * 後端用 page.route 假造；重播骨架點來源沒有影片，關鍵幀是瀏覽器畫的骨架圖。
 */
const FAST3 = `/live/bicep_curl?pose=${encodeURIComponent(FAST3_URL)}&speed=1&idle=30`
/**
 * e2e 不靠機器快慢（ROY-793，#127 審查 P2-1）：機器忙（load average 高）時，第 1 下光是編 JPEG、送出去就超過 1.5 秒，
 * 退回只看規則（產品行為是對的）。要看模型結果的 c 用開發模式的 `?judgeWait=` 放寬等待；
 * 要看「等不到就照規則」的 d 照正式的 1.5 秒，假後端等頁面照規則上色了才回（一定比等待時間晚），不比牆鐘。
 */
const RELAXED_WAIT_MS = 8000
const WAIT_MS = 1500
const card = (page: Page, n: number) => page.locator(`[data-testid="live-reps"] [data-rep="${n}"]`)

test.describe('每一下經後端問決策模型（ROY-781 第 3a 階段）', () => {
  test('a、g：同意後每一下送一次（meta＋三張關鍵幀、合大小上限、同一組同一個 set_key）；拿到 200 後「細節」出現這組的 AI 流程紀錄', async ({ page }, info) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await setup(page, { lang: 'zh', consentCloud: true })
    // 第 1 下先不回：確認沒拿到 200 時沒有連結，再放行
    let release = () => {}
    const gate = new Promise<void>((ok) => (release = ok))
    const sent = await liveReps(page, (meta, i) => ({ status: 200, body: liveRepResult(meta, (r) => r.flagged), wait: i === 0 ? gate : undefined }))
    await page.goto(LIVE)
    const log = await record(page)
    const link = page.getByTestId('live-agent-log')
    await expect.poll(() => sent.length, { timeout: 60_000 }).toBeGreaterThanOrEqual(1)
    await expect(link, '還沒拿到 200：沒有連結').toHaveCount(0)
    release()
    await expect(link).toHaveAttribute('href', `/agent-log/web-${sent[0].meta.set_key}`, { timeout: 5000 })
    await expect(link).toHaveText('看這組的 AI 流程紀錄')
    expect(await link.evaluate((a) => a.closest('details') !== null), '連結在「細節」裡').toBe(true)
    // 細節一進來就是打開的（ROY-796），不用先點開
    await expect(link).toBeVisible()
    await page.screenshot({ path: info.outputPath('live-judge-log-link.png') })

    await expect.poll(() => judgedReqs(sent).length, { timeout: 60_000 }).toBe(3)
    // 這組結束（最後一下 4 秒後）、夾具播完：不再送
    await replayedTo(page, FIXTURE_END)
    await page.waitForTimeout(500)
    // ROY-796 第 2 個 PR：每一下到位送一次 peak（meta＋已經有的 bottom、mid）、結算送一次 final（只有 meta＋規則）
    const peaks = sent.filter((s) => s.meta.phase === 'peak')
    const finals = judgedReqs(sent)
    expect(peaks.map((s) => s.meta.rep), '每一下到位送一次 peak').toEqual([1, 2, 3])
    expect(finals.map((s) => [s.meta.rep, s.meta.phase]), '每一下結算送一次 final').toEqual([
      [1, 'final'],
      [2, 'final'],
      [3, 'final'],
    ])
    expect(sent[0].meta.set_key).toMatch(UUID)
    expect(new Set(sent.map((s) => s.meta.set_key)).size, '同一組同一個 set_key').toBe(1)
    for (const s of finals) {
      expect(s.meta.exercise).toBe('bicep_curl')
      expect(s.meta.view ?? null).toBeNull()
      // 瀏覽器規則換成後端的規則 id（DESIGN §3.2）；到位、放到底沒有對應的後端規則，不送
      expect(s.meta.rules.map((r) => r.rule_id)).toEqual(['upper_arm_swing', 'trunk_swing', 'eccentric_fast'])
      for (const r of s.meta.rules) {
        expect(typeof r.value).toBe('number')
        expect(r.flagged).toBe(false)
      }
      expect(s.names, 'final 不帶圖').toEqual(['meta'])
    }
    for (const s of peaks) {
      expect(s.meta.exercise).toBe('bicep_curl')
      expect(s.meta.view ?? null).toBeNull()
      expect(s.meta.rules, 'peak 不帶規則').toBeUndefined()
      // 到位時這一下還沒結束：彎舉有 bottom（到位）、mid（舉起的中間），沒有 top（回到起點）
      expect(s.names).toEqual(['meta', 'bottom', 'mid'])
      for (const img of s.images) {
        expect(img.type, img.name).toBe('image/jpeg')
        expect(img.bytes, img.name).toBeGreaterThan(1000)
        expect(img.bytes, img.name).toBeLessThanOrEqual(300_000)
        expect(Math.min(img.w, img.h), `${img.name} ${img.w}x${img.h}`).toBeGreaterThanOrEqual(256)
        expect(Math.max(img.w, img.h), `${img.name} ${img.w}x${img.h}`).toBeLessThanOrEqual(1568)
      }
      expect(s.total).toBeLessThanOrEqual(1_000_000)
    }
    const { pops } = await log()
    expect(pops, `等模型時先中性（全部：${pops.join(' ')}）`).toContain('1:pending')
    expect(finalTones(pops).slice(0, 3)).toEqual(['1:ok', '2:ok', '3:ok'])
  })

  test('b：規則說錯、模型也說錯（agree）→ 紅、扣 5 分、Coach G 搖頭；同一條連錯 2 下才出長句', async ({ page }, info) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await setup(page, { lang: 'zh', consentCloud: true })
    const sent = await liveReps(page, (meta) => ({ status: 200, body: liveRepResult(meta, (r) => r.flagged) }))
    await page.goto(FAST3)
    const log = await record(page)
    await expect.poll(async () => finalTones((await log()).pops), { timeout: 60_000 }).toEqual(['1:fix', '2:fix', '3:fix'])
    expect(judgedReqs(sent).map((s) => s.meta.rules.find((r) => r.rule_id === 'eccentric_fast')?.flagged)).toEqual([true, true, true])
    for (const n of [1, 2, 3]) {
      await expect(card(page, n)).toContainText('95')
      await expect(card(page, n).locator('[data-status="fix"]')).toHaveCount(1)
    }
    await expect(page.getByTestId('live-score')).toHaveAttribute('data-score', '95')
    await page.screenshot({ path: info.outputPath('live-judge-agree-fix.png') })
    const { pops, reactions, kinds } = await log()
    expect(pops).toContain('1:pending')
    expect(reactions, 'Coach G 每一下都搖頭').toEqual(['1:bad', '2:bad', '3:bad'])
    expect(kinds, `第 2 下兩邊都說錯，連錯 2 下出長句（全部：${kinds.join(' ')}）`).toContain('long')
  })

  test('c：規則說錯、模型說對（disagree）→ 綠、不扣分、Coach G 不搖頭', async ({ page }, info) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await setup(page, { lang: 'zh', consentCloud: true })
    await liveReps(page, (meta) => ({ status: 200, body: liveRepResult(meta, () => false) }))
    await page.goto(`${FAST3}&judgeWait=${RELAXED_WAIT_MS}`)
    const log = await record(page)
    await expect.poll(async () => finalTones((await log()).pops), { timeout: 60_000 }).toEqual(['1:ok', '2:ok', '3:ok'])
    for (const n of [1, 2, 3]) {
      await expect(card(page, n)).toContainText('100')
      await expect(card(page, n).locator('[data-status="fix"]')).toHaveCount(0)
    }
    await expect(page.getByTestId('live-score')).toHaveAttribute('data-score', '100')
    await page.screenshot({ path: info.outputPath('live-judge-disagree-ok.png') })
    const { reactions, kinds } = await log()
    expect(reactions, 'Coach G 跳起來、不搖頭').toEqual(['1:good', '2:good', '3:good'])
    expect(kinds.filter((k) => k === 'fix' || k === 'long'), `只有一邊說錯不講要改（全部：${kinds.join(' ')}）`).toEqual([])
  })

  test('d：模型比等待時間晚回 → 等滿 1.5 秒照規則上色；等待中小卡是中性的；晚到的結果不改顏色', async ({ page }, info) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await setup(page, { lang: 'zh', consentCloud: true })
    // 晚到的模型說「對」：要是被採用，顏色會變綠。每一下的回應都卡住，等頁面那一下照規則上色了才放行
    const gates = [1, 2, 3].map(() => {
      let open = () => {}
      const wait = new Promise<void>((ok) => (open = ok))
      return { open, wait }
    })
    const sent = await liveReps(page, (meta) => ({ status: 200, body: liveRepResult(meta, () => false), wait: gates[meta.rep - 1]?.wait }))
    await page.goto(`${FAST3}&judgeWait=${WAIT_MS}`)
    const log = await record(page)
    await expect(page.getByTestId('live-rep-pop')).toHaveAttribute('data-tone', 'pending', { timeout: 60_000 })
    await page.screenshot({ path: info.outputPath('live-judge-pending.png') })
    for (const n of [1, 2, 3]) {
      await expect.poll(async () => (await log()).pops, { timeout: 60_000 }).toContain(`${n}:fix`)
      const req = sent.find((s) => s.meta.rep === n)
      expect(req, `第 ${n} 下有送出去`).toBeDefined()
      expect(req!.repliedAt, `第 ${n} 下：模型還沒回就照規則上色`).toBeUndefined()
      gates[n - 1].open()
    }
    // 晚到的 200 都回了（每一下的 peak 放行後才送 final，也回了）、頁面也收到了（這組的 AI 流程紀錄連結出現）
    await expect.poll(() => sent.filter((s) => s.repliedAt).length, { timeout: 10_000 }).toBe(6)
    await expect(page.getByTestId('live-agent-log')).toHaveAttribute('data-set', 'current', { timeout: 10_000 })
    await page.waitForTimeout(500)
    const { pops, popTimes, settled, waitCards, reactions } = await log()
    expect(finalTones(pops), '晚到的結果不改顏色').toEqual(['1:fix', '2:fix', '3:fix'])
    expect(pops.filter((p) => p.endsWith(':ok')), `從來沒變綠（全部：${pops.join(' ')}）`).toEqual([])
    expect(waitCards, '等待中：小卡每項都是中性').toContain('1:5:0')
    for (const n of [1, 2, 3]) {
      const t0 = popTimes.find(([p]) => p === `${n}:pending`)?.[1]
      const t1 = popTimes.find(([p]) => p === `${n}:fix`)?.[1]
      expect(t0, `第 ${n} 下先中性`).toBeDefined()
      // 結算時間和變色時間都是頁面的 performance.now：等待從結算之後才開始算，變色一定在結算 1.5 秒之後
      const waited = t1! - settled[n]
      expect(waited, `第 ${n} 下從結算到變色 ${Math.round(waited)} ms`).toBeGreaterThanOrEqual(WAIT_MS - 5)
    }
    expect(reactions).toEqual(['1:bad', '2:bad', '3:bad'])
    await expect(page.getByTestId('live-score')).toHaveAttribute('data-score', '95')
  })

  test('e：端點沒開（404）→ 只看規則、頁面沒有錯誤訊息，這組後面不再送', async ({ page }) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await setup(page, { lang: 'zh', consentCloud: true })
    const sent = await liveReps(page, () => ({ status: 404 }))
    await page.goto(LIVE)
    const log = await record(page)
    await expect.poll(async () => finalTones((await log()).pops), { timeout: 60_000 }).toEqual(['1:ok', '2:ok', '3:ok'])
    await replayedTo(page, FIXTURE_END)
    await page.waitForTimeout(500)
    expect(sent.map((s) => s.meta.rep), '404 一次之後這組不再送').toEqual([1])
    await expect(page.getByTestId('live-page').getByRole('alert')).toHaveCount(0)
    await expect(page.getByTestId('live-page')).not.toContainText(/404|not_found|GC_LIVE_JUDGE/)
    await expect(page.getByTestId('live-agent-log')).toHaveCount(0)
  })

  test('h：換組後 AI 流程紀錄的連結不會默默指向上一組（第 1 組拿到 200、第 2 組 404；上一組晚到的 200 不會變回這組）', async ({ page }, info) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await setup(page, { lang: 'zh', consentCloud: true })
    // 第 1 組回 200，第 3 下卡住、等這組結束換組後才回（上一組晚到的 200）；第 2 組回 404
    let open = () => {}
    const late = new Promise<void>((ok) => (open = ok))
    let first: string | null = null
    const sent = await liveReps(page, (meta) => {
      first ??= meta.set_key
      if (meta.set_key !== first) return { status: 404 }
      return { status: 200, body: liveRepResult(meta, () => false), wait: meta.rep === 3 ? late : undefined }
    })
    await page.goto(`/live/bicep_curl?pose=${encodeURIComponent(TWO_SETS_URL)}&speed=2`)
    const log = await record(page)
    const link = page.getByTestId('live-agent-log')
    await expect.poll(() => first, { timeout: 60_000 }).not.toBeNull()
    const set1 = `/agent-log/web-${first}`
    await expect(link).toHaveAttribute('href', set1, { timeout: 10_000 })
    await expect(link).toHaveText('看這組的 AI 流程紀錄')

    // 第 1 組結束（小卡歸零）→ 換組：連結寫明是上一組
    await expect.poll(async () => (await log()).repCounts.join(','), { timeout: 60_000 }).toMatch(/3,0$|3,0,/)
    await expect(link).toHaveText('看上一組的 AI 流程紀錄')
    await expect(link).toHaveAttribute('data-set', 'previous')
    await expect(link).toHaveAttribute('href', set1)
    // 上一組晚到的 200：不會變回「這組」
    open()
    await expect.poll(() => sent.find((s) => s.meta.set_key === first && s.meta.rep === 3)?.repliedAt, { timeout: 10_000 }).toBeDefined()
    // 第 2 組的第 1 下：404
    await expect.poll(() => sent.filter((s) => s.meta.set_key !== first && s.repliedAt).length, { timeout: 60_000 }).toBeGreaterThanOrEqual(1)
    await page.waitForTimeout(500)
    await expect(link).toHaveAttribute('data-set', 'previous')
    await expect(link).toHaveAttribute('href', set1)
    await expect(link).toBeVisible() // 細節一進來就是打開的（ROY-796）
    await page.screenshot({ path: info.outputPath('live-judge-log-link-previous.png') })
    const { links } = await log()
    expect(links, '連結只有：這組（第 1 組）→ 上一組（第 1 組），沒有別的').toEqual([`current:${set1}`, `previous:${set1}`])
  })
})
