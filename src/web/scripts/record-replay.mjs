#!/usr/bin/env node
/**
 * 對真後端錄一場給重播用（D8b1 步驟 2）：健康檢查 → 上傳 → 每秒輪詢到結束（每次不一樣的回應都存）
 * → session、報告、序列、動作目錄 → manifest。輸出到 public/replay/<run>/，並把 run 加進 public/replay/index.json。
 *
 *   node src/web/scripts/record-replay.mjs --base http://localhost:8611 --video <影片> [選項]
 *
 *   --base <網址>       後端入口（不存進紀錄）
 *   --video <檔>        要上傳的影片
 *   --exercise <id>     預設 bicep_curl
 *   --user <id>         上傳用的 user_id，預設 replay_recorder（不要用真人的）
 *   --note <文字>       寫進 manifest（例：這場是走路骨架、哪些站是假的）
 *   --keep-media        存影片與關鍵幀（只有入鏡的人同意時才加）；影片檔不進 repo（.gitignore）
 *   --out <資料夾>      預設 src/web/public/replay
 *   --timeout <秒>      等分析結束最多幾秒，預設 300
 *   示範碼：環境變數 GC_API_TOKEN（跟 contracts 的 api:check 同一個）；不從參數讀，免得留在 shell 歷史。
 *
 * 存檔前掃每個回應：有示範碼、內網位址、tailnet 網域就整場不存（結束碼 1）；健康檢查的主機名改成 redacted 並記在 manifest。
 * 結束碼：0 存好了；1 後端錯、掃到不該公開的東西、逾時；2 參數錯。
 */
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { basename, dirname, extname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'

const HERE = dirname(fileURLToPath(import.meta.url))
const LIVE_SOURCE = 'live-backend'
const POLL_MS = 1000
const PLACEHOLDER_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAEAAAAAwCAIAAAAuKetIAAAAQElEQVR42u3PMQ0AAAwDoPpXVlm1sHcJOCB9LgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICVwP3MCGlAxJ6DgAAAABJRU5ErkJggg==',
  'base64',
)
const TYPES = { '.mp4': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm', '.m4v': 'video/mp4' }

function usage(msg) {
  if (msg) console.error(`record-replay: ${msg}`)
  console.error('usage: node src/web/scripts/record-replay.mjs --base <url> --video <file> [--exercise id] [--note text] [--keep-media]')
  process.exit(2)
}

const { values: a } = parseArgs({
  options: {
    base: { type: 'string' },
    video: { type: 'string' },
    exercise: { type: 'string', default: 'bicep_curl' },
    user: { type: 'string', default: 'replay_recorder' },
    note: { type: 'string' },
    'keep-media': { type: 'boolean', default: false },
    out: { type: 'string', default: join(HERE, '..', 'public', 'replay') },
    timeout: { type: 'string', default: '300' },
    help: { type: 'boolean', short: 'h', default: false },
  },
})
if (a.help) usage()
if (!a.base) usage('missing --base')
if (!a.video || !existsSync(a.video)) usage(`missing or not found --video ${a.video ?? ''}`)
const BASE = a.base.replace(/\/+$/, '')
const TOKEN = process.env.GC_API_TOKEN ?? ''
const HEADERS = TOKEN ? { Authorization: `Bearer ${TOKEN}` } : {}
const TIMEOUT_S = Number(a.timeout)

/* ---------- 錄 ---------- */
const responses = [] // {method, path, status, t_ms, text}
let t0 = null
const now = () => Math.round(performance.now() - t0)

async function call(method, path, init = {}) {
  if (t0 === null) t0 = performance.now()
  const res = await fetch(BASE + path, {
    method,
    ...init,
    headers: { Accept: 'application/json', ...HEADERS, ...(init.headers ?? {}) },
    signal: AbortSignal.timeout(60_000),
  })
  const text = await res.text()
  return { method, path, status: res.status, t_ms: now(), text }
}

/** 存一筆；跟同一路徑上一筆完全一樣就不存（重播時沿用上一筆，間隔不變）。 */
function keep(r) {
  const prev = responses.findLast((x) => x.method === r.method && x.path === r.path)
  if (prev && prev.status === r.status && prev.text === r.text) return r
  responses.push(r)
  console.log(`  ${String(r.t_ms).padStart(6)} ms  ${r.method} ${r.path} -> ${r.status}`)
  return r
}

const json = (r) => {
  try {
    return JSON.parse(r.text)
  } catch {
    return null
  }
}

function fail(msg) {
  console.error(`record-replay: FAIL ${msg}`)
  process.exit(1)
}

console.log(`record-replay: base=(not stored) exercise=${a.exercise} video=${basename(a.video)} keep_media=${a['keep-media']}`)
const health = keep(await call('GET', '/api/health'))
const h = json(health)
if (health.status !== 200 || !h?.commit) fail(`GET /api/health -> ${health.status}: ${health.text.slice(0, 200)}`)
keep(await call('GET', '/api/limits'))
keep(await call('GET', '/api/exercises'))

const ext = extname(a.video).toLowerCase()
const form = new FormData()
form.append('video', new Blob([readFileSync(a.video)], { type: TYPES[ext] ?? 'application/octet-stream' }), `clip${ext}`)
form.append('exercise', a.exercise)
form.append('user_id', a.user)
form.append('consent_cloud', 'true')
const created = keep(await call('POST', '/api/jobs', { body: form }))
if (created.status === 401) fail('POST /api/jobs -> 401: set GC_API_TOKEN to the access code')
if (created.status !== 202) fail(`POST /api/jobs -> ${created.status}: ${created.text.slice(0, 200)}`)
const jobId = json(created)?.job_id
if (!jobId) fail('POST /api/jobs: no job_id')
const jobPath = `/api/jobs/${encodeURIComponent(jobId)}`

let job = null
const deadline = Date.now() + TIMEOUT_S * 1000
while (Date.now() < deadline) {
  const r = keep(await call('GET', jobPath))
  job = json(r)
  if (r.status !== 200) fail(`GET ${jobPath} -> ${r.status}`)
  if (job?.state === 'done' || job?.state === 'failed') break
  await new Promise((ok) => setTimeout(ok, POLL_MS))
}
if (job?.state !== 'done' && job?.state !== 'failed') fail(`job not finished in ${TIMEOUT_S} s`)
keep(await call('GET', `${jobPath}/events?after=0`))

const sessionId = job.session_id ?? null
const media = []
if (sessionId) {
  const sp = `/api/sessions/${encodeURIComponent(sessionId)}`
  const session = json(keep(await call('GET', sp)))
  keep(await call('GET', `${sp}/report`))
  keep(await call('GET', `${sp}/series`))
  for (const k of session?.keyframes ?? []) media.push({ kind: 'keyframe', path: `${sp}/keyframes/${encodeURIComponent(k.id)}` })
  const v = session?.media?.video_url
  if (typeof v === 'string' && v.startsWith('/api/')) media.push({ kind: 'video', path: v.split('?')[0] })
  else if (v) media.push({ kind: 'video', path: `${sp}/video`, note: 'video_url is not an /api/ path (signed URL); not recorded' })
}

/* ---------- 存檔前掃描 ---------- */
const PRIVATE = [
  [/\b10\.(?:\d{1,3}\.){2}\d{1,3}\b/, 'private IPv4 10/8'],
  [/\b192\.168\.\d{1,3}\.\d{1,3}\b/, 'private IPv4 192.168/16'],
  [/\b172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b/, 'private IPv4 172.16/12'],
  [/\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b/, 'CGNAT/tailnet IPv4 100.64/10'],
  [/\.ts\.net\b/i, 'tailnet domain'],
  [/\.local\b/i, 'mDNS .local name'],
]
const redactions = []
for (const r of responses) {
  if (r.path === '/api/health' && r.status === 200) {
    const body = json(r)
    if (body && typeof body.hostname === 'string') {
      body.hostname = 'redacted'
      r.text = JSON.stringify(body)
      redactions.push('GET /api/health: hostname')
    }
  }
}
const baseHost = new URL(BASE).hostname
const problems = []
for (const r of responses) {
  if (TOKEN && r.text.includes(TOKEN)) problems.push(`${r.method} ${r.path}: contains the access code`)
  for (const [re, what] of PRIVATE) if (re.test(r.text)) problems.push(`${r.method} ${r.path}: ${what}`)
  if (!['localhost', '127.0.0.1'].includes(baseHost) && r.text.includes(baseHost))
    problems.push(`${r.method} ${r.path}: contains the backend host name`)
}
if (problems.length) fail(`not saved; found things that must not be public:\n  ${problems.join('\n  ')}`)

/* ---------- 存 ---------- */
const recordedAt = new Date().toISOString()
const commit = String(h.commit)
const run = `${recordedAt.slice(0, 10).replaceAll('-', '')}-${a.exercise}-${commit}`.replace(/[^\w.-]/g, '_')
const OUT = resolve(a.out)
const dir = join(OUT, run)
rmSync(dir, { recursive: true, force: true })
mkdirSync(join(dir, 'responses'), { recursive: true })

const slug = (s) => s.replace(/^\/api\//, '').replace(/[^\w]+/g, '_').replace(/^_|_$/g, '').slice(0, 60)
const entries = responses.map((r, i) => {
  const file = `responses/${String(i).padStart(3, '0')}-${r.method.toLowerCase()}-${slug(r.path)}.json`
  writeFileSync(join(dir, file), r.text.endsWith('\n') ? r.text : `${r.text}\n`)
  return { method: r.method, path: r.path, status: r.status, t_ms: r.t_ms, file }
})

/* 影片與關鍵幀：照 API 路徑放在 run 資料夾下（畫面用 base＋路徑就拿得到）。沒加 --keep-media 就放占位圖、影片不放。 */
const mediaOut = []
for (const m of media) {
  const file = m.path.replace(/^\//, '')
  if (m.note) {
    mediaOut.push({ kind: m.kind, path: m.path, file: null, stored: false, note: m.note })
    continue
  }
  if (a['keep-media']) {
    const r = await fetch(BASE + m.path, { headers: HEADERS, signal: AbortSignal.timeout(60_000) })
    if (r.ok) {
      mkdirSync(dirname(join(dir, file)), { recursive: true })
      writeFileSync(join(dir, file), Buffer.from(await r.arrayBuffer()))
      mediaOut.push({ kind: m.kind, path: m.path, file, stored: true })
      continue
    }
    mediaOut.push({ kind: m.kind, path: m.path, file: null, stored: false, note: `HTTP ${r.status}` })
    continue
  }
  if (m.kind === 'keyframe') {
    mkdirSync(dirname(join(dir, file)), { recursive: true })
    writeFileSync(join(dir, file), PLACEHOLDER_PNG)
  }
  mediaOut.push({
    kind: m.kind,
    path: m.path,
    file: m.kind === 'keyframe' ? file : null,
    stored: false,
    note: m.kind === 'keyframe' ? 'placeholder image (no consent recorded)' : 'not stored (no consent recorded)',
  })
}

const manifest = {
  format: 1,
  source: LIVE_SOURCE,
  recorded_at: recordedAt,
  backend_commit: commit,
  backend_version: h.version,
  backend_runner: h.runner,
  exercise: a.exercise,
  job_id: jobId,
  session_id: sessionId,
  ...(a.note ? { note: a.note } : {}),
  redactions,
  responses: entries,
  media: mediaOut,
}
writeFileSync(join(dir, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`)

const indexPath = join(OUT, 'index.json')
const index = existsSync(indexPath) ? JSON.parse(readFileSync(indexPath, 'utf8')) : { default: run, runs: [] }
index.runs = [run, ...(index.runs ?? []).filter((r) => r !== run && existsSync(join(OUT, r, 'manifest.json')))]
index.default = run
writeFileSync(indexPath, `${JSON.stringify(index, null, 2)}\n`)

const sha = createHash('sha256').update(readFileSync(join(dir, 'manifest.json'))).digest('hex').slice(0, 12)
console.log(
  `record-replay: saved ${run}: job=${job.state} session=${sessionId ?? '-'} responses=${entries.length} ` +
    `media=${mediaOut.length} (stored ${mediaOut.filter((m) => m.stored).length}) manifest_sha256=${sha}`,
)
