import { useSyncExternalStore } from 'react'
import { z } from 'zod'

/**
 * 重播（D8b1 步驟 2）：播一場「真後端跑過」的紀錄。紀錄由 `scripts/record-replay.mjs` 打真後端錄下，
 * 放在 `public/replay/<run>/`：`manifest.json`＋`responses/*.json`（每個回應原樣一個檔）。
 * 這個檔只有純函式與狀態，畫面（ReplayPage、ReplayBanner）與資料來源（lib/api/sources/replay.ts）共用。
 */
export const REPLAY_ROOT = '/replay'
/** manifest 的 source 一定要是這個；mock 範例或手寫的資料不能拿來冒充。 */
export const LIVE_SOURCE = 'live-backend'
const RUN_KEY = 'gc.replay.run'

const ResponseEntry = z.strictObject({
  method: z.enum(['GET', 'POST']),
  /** 打的路徑（含查詢字串），不含後端網址 */
  path: z.string().startsWith('/api/'),
  status: z.number().int().min(100).max(599),
  /** 從錄製開始（第一個請求送出）算的毫秒，回應收到的時間 */
  t_ms: z.number().int().nonnegative(),
  file: z.string().regex(/^responses\/[\w.-]+\.json$/),
})

const MediaEntry = z.strictObject({
  kind: z.enum(['video', 'keyframe']),
  path: z.string().startsWith('/api/'),
  /** 存了才有：相對 run 資料夾的檔名（照 API 路徑放，畫面用 base＋路徑就拿得到） */
  file: z.string().nullable(),
  stored: z.boolean(),
  note: z.string().optional(),
})

export const Manifest = z.strictObject({
  format: z.literal(1),
  source: z.string(),
  recorded_at: z.iso.datetime({ offset: true }),
  backend_commit: z.string().min(1),
  backend_version: z.string().optional(),
  backend_runner: z.string().optional(),
  exercise: z.string().min(1),
  job_id: z.string().min(1),
  session_id: z.string().nullable(),
  note: z.string().optional(),
  /** 存檔前改掉的欄位（例：主機名），照實列出 */
  redactions: z.array(z.string()),
  responses: z.array(ResponseEntry).min(1),
  media: z.array(MediaEntry),
})
export type Manifest = z.infer<typeof Manifest>
export type ResponseEntry = z.infer<typeof ResponseEntry>

export type Checked = { ok: true; manifest: Manifest } | { ok: false; reason: string }

/** 載入前的守門：格式、來源、要有上傳與進度。不合就回原因（畫面照原因顯示，不載入）。 */
export function checkManifest(raw: unknown): Checked {
  const source = (raw as { source?: unknown } | null)?.source
  if (source !== LIVE_SOURCE)
    return {
      ok: false,
      reason: `source is ${JSON.stringify(source ?? null)}, not "${LIVE_SOURCE}": only runs recorded from the real backend can be replayed`,
    }
  const parsed = Manifest.safeParse(raw)
  if (!parsed.success)
    return {
      ok: false,
      reason: `manifest format: ${parsed.error.issues
        .slice(0, 3)
        .map((i) => `${i.path.join('.') || '(root)'} ${i.message}`)
        .join('; ')}`,
    }
  const m = parsed.data
  const jobPath = `/api/jobs/${encodeURIComponent(m.job_id)}`
  if (!m.responses.some((r) => r.method === 'POST' && r.path === '/api/jobs' && r.status === 202))
    return { ok: false, reason: 'no upload (POST /api/jobs → 202) in this recording' }
  if (!m.responses.some((r) => r.method === 'GET' && r.path === jobPath))
    return { ok: false, reason: `no progress (GET ${jobPath}) in this recording: a report alone is not a replay` }
  return { ok: true, manifest: m }
}

/** 上傳送出的時間（重播從這裡開始算）。 */
export function uploadTime(m: Manifest): number {
  return m.responses.find((r) => r.method === 'POST' && r.path === '/api/jobs')?.t_ms ?? 0
}

/**
 * 某個時間點該回哪一筆：同方法、同路徑（先比含查詢字串，沒有再只比路徑）裡，
 * 最後一筆 t_ms ≤ at 的；都還沒到就回第一筆（第一次輪詢時後端也已經有回應）。
 */
export function pickResponse(m: Manifest, method: string, path: string, at: number): ResponseEntry | null {
  const exact = m.responses.filter((r) => r.method === method && r.path === path)
  const bare = path.split('?')[0]
  const list = exact.length ? exact : m.responses.filter((r) => r.method === method && r.path.split('?')[0] === bare)
  if (!list.length) return null
  let hit = list[0]
  for (const r of list) if (r.t_ms <= at) hit = r
  return hit
}

/* ---------- 目前選的紀錄、時鐘、載入狀態（模組內一份，給 useSyncExternalStore） ---------- */

export type ReplayState =
  | { status: 'idle' | 'loading'; run: string | null }
  | { status: 'ready'; run: string; manifest: Manifest }
  | { status: 'rejected' | 'error'; run: string | null; reason: string }

let state: ReplayState = { status: 'idle', run: null }
let loading: Promise<ReplayState> | null = null
/** 開始重播的時刻（performance.now()）；null＝沒在播，一律回最後的狀態 */
let startedAt: number | null = null
const listeners = new Set<() => void>()
const bodies = new Map<string, Promise<string>>()

function set(next: ReplayState) {
  state = next
  for (const l of [...listeners]) l()
}

export function subscribeReplay(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
export const getReplayState = (): ReplayState => state

export function selectedRun(): string | null {
  try {
    return globalThis.localStorage?.getItem(RUN_KEY) ?? null
  } catch {
    return null
  }
}

export function selectRun(run: string): void {
  try {
    globalThis.localStorage?.setItem(RUN_KEY, run)
  } catch {
    /* 存不進去就只在這次有效 */
  }
  if (state.run !== run) {
    loading = null
    startedAt = null
    set({ status: 'idle', run })
  }
}

/** 重播的網址前綴；關鍵幀、影片這類直接用網址的也會落在這個資料夾下。 */
export const runBase = (): string => `${REPLAY_ROOT}/${encodeURIComponent(state.run ?? selectedRun() ?? '_')}`

async function getJson(url: string): Promise<unknown> {
  const res = await fetch(url, { headers: { Accept: 'application/json' }, cache: 'no-cache' })
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`)
  try {
    return await res.json()
  } catch {
    throw new Error(`${url}: not JSON`)
  }
}

export type ReplayIndex = { default: string; runs: string[] }

export async function loadIndex(): Promise<ReplayIndex> {
  const raw = (await getJson(`${REPLAY_ROOT}/index.json`)) as Partial<ReplayIndex>
  if (!Array.isArray(raw?.runs) || typeof raw.default !== 'string' || !raw.runs.includes(raw.default))
    throw new Error(`${REPLAY_ROOT}/index.json: needs {default, runs[]} with default in runs`)
  return { default: raw.default, runs: raw.runs.filter((r): r is string => typeof r === 'string') }
}

/** 載入目前選的紀錄（沒選就用 index.json 的 default）；同時只載一次。 */
export function loadReplay(): Promise<ReplayState> {
  if (state.status === 'ready' || state.status === 'rejected') return Promise.resolve(state)
  if (loading) return loading
  loading = (async (): Promise<ReplayState> => {
    let run = state.run ?? selectedRun()
    set({ status: 'loading', run })
    try {
      if (!run) {
        run = (await loadIndex()).default
        selectRun(run)
      }
      const checked = checkManifest(await getJson(`${REPLAY_ROOT}/${encodeURIComponent(run)}/manifest.json`))
      set(checked.ok ? { status: 'ready', run, manifest: checked.manifest } : { status: 'rejected', run, reason: checked.reason })
    } catch (error) {
      set({ status: 'error', run, reason: error instanceof Error ? error.message : String(error) })
    }
    loading = null
    return state
  })()
  return loading
}

/** 重新載入（換了紀錄、或想重試）。 */
export function reloadReplay(): Promise<ReplayState> {
  loading = null
  bodies.clear()
  set({ status: 'idle', run: state.run ?? selectedRun() })
  return loadReplay()
}

/** 從上傳那一刻開始照原本的間隔播。 */
export function startClock(): void {
  startedAt = performance.now()
}

/** 現在播到紀錄裡的哪個時間點（毫秒）；沒按開始就是最後。 */
export function replayTime(m: Manifest): number {
  return startedAt === null ? Number.POSITIVE_INFINITY : uploadTime(m) + (performance.now() - startedAt)
}

function errorResponse(status: number, code: string, message: string): Response {
  return new Response(JSON.stringify({ error: { code, message } }), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function body(run: string, file: string): Promise<string> {
  const url = `${REPLAY_ROOT}/${encodeURIComponent(run)}/${file}`
  let p = bodies.get(url)
  if (!p) {
    p = fetch(url, { cache: 'no-cache' }).then((r) => {
      if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`)
      return r.text()
    })
    p.catch(() => bodies.delete(url))
    bodies.set(url, p)
  }
  return p
}

/** 資料來源的 fetch：照目前播到的時間回錄下的回應；上傳（POST /api/jobs）就從頭開始播。 */
export async function replayFetch(url: string, init: RequestInit): Promise<Response> {
  const s = await loadReplay()
  if (s.status !== 'ready')
    return errorResponse(503, 'replay_rejected', 'reason' in s ? s.reason : 'replay recording not loaded')
  const method = (init.method ?? 'GET').toUpperCase()
  const prefix = `${REPLAY_ROOT}/${encodeURIComponent(s.run)}`
  const path = url.startsWith(prefix) ? url.slice(prefix.length) : url
  if (method === 'POST' && path === '/api/jobs') startClock()
  const hit = pickResponse(s.manifest, method, path, replayTime(s.manifest))
  if (!hit) return errorResponse(404, 'not_found', `replay recording has no ${method} ${path}`)
  return new Response(await body(s.run, hit.file), { status: hit.status, headers: { 'Content-Type': 'application/json' } })
}

/** 代入字串裡的 `{名字}`。 */
export const fill = (template: string, vars: Record<string, string | number>): string =>
  template.replace(/\{(\w+)\}/g, (m, key: string) => (key in vars ? String(vars[key]) : m))

/** 錄製時間給人看（UTC，到分）：2026-12-11 03:40 UTC。 */
export const shortTime = (iso: string): string => `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`

export function useReplayState(): ReplayState {
  return useSyncExternalStore(subscribeReplay, getReplayState)
}
