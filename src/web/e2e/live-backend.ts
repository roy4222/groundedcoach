/// <reference lib="dom" />
// ↑ addInitScript／evaluate 裡的程式跑在瀏覽器：要 DOM 型別。
import { expect, type Page, type TestInfo } from '@playwright/test'

/**
 * 對真後端（C 區塊的收流端）跑即時 e2e 的共用設定（D8d4）。
 * - `GC_E2E_BACKEND_URL`：後端入口（例：`http://127.0.0.1:8765`）；沒設就 skip。
 * - `GC_E2E_ACCESS_CODE`（或 `E2E_LIVE_ACCESS_CODE`）：示範碼；後端沒裝守門時可以不給。
 * - `GC_E2E_CORS_BRIDGE=0`：後端有 CORS 之後關掉轉接。
 * 影像、WebSocket、WebRTC 的連線都是瀏覽器直接連後端；只有 HTTP 信令可能經過下面的 CORS 轉接。
 */
export const BACKEND = (process.env.GC_E2E_BACKEND_URL ?? process.env.E2E_LIVE_API_BASE ?? '').replace(/\/+$/, '')
export const ACCESS_CODE = process.env.GC_E2E_ACCESS_CODE ?? process.env.E2E_LIVE_ACCESS_CODE ?? ''
export const SKIP_REASON = '沒設 GC_E2E_BACKEND_URL（要先起 C 區塊的收流端）'

/** 假相機：`GC_E2E_FAKE_VIDEO` 給了就餵那個檔（.y4m／.mjpeg，只放本機），沒給就是 Chromium 的測試圖。 */
export function fakeCameraArgs(): string[] {
  const file = process.env.GC_E2E_FAKE_VIDEO
  return [
    '--use-fake-ui-for-media-stream',
    '--use-fake-device-for-media-stream',
    ...(file ? [`--use-file-for-fake-video-capture=${file}`] : []),
  ]
}

/**
 * 後端還沒送 CORS 標頭：前端（localhost 開的 dev server）打另一個埠的後端，瀏覽器會擋。
 * 轉接：瀏覽器對後端的 HTTP 請求由 Playwright 原樣轉給後端，回應補上 CORS 標頭（內容不動）。
 * 正式做法（PM 12/11 定）：C 區塊守門模組加「允許的前端網址」設定，預設只允許本機和同源；有了之後設
 * GC_E2E_CORS_BRIDGE=0 關掉轉接再跑。真手機沒有這個轉接，所以真手機測之前後端要先有這個設定。
 */
async function corsBridge(page: Page) {
  if (process.env.GC_E2E_CORS_BRIDGE === '0') return
  const cors = {
    'access-control-allow-origin': '*',
    'access-control-allow-headers': 'authorization, content-type',
    'access-control-allow-methods': 'GET, POST, DELETE, OPTIONS',
  }
  await page.route(`${BACKEND}/api/**`, async (route) => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors })
    const response = await route.fetch()
    await route.fulfill({ response, headers: { ...response.headers(), ...cors } })
  })
}

/**
 * 瀏覽器這端的紀錄：每條 RTCPeerConnection 的狀態、gc-events／即時 WebSocket 收到的事件型別、狀態列出現過的字、次數的變化；
 * 提示：後端送來的 cue（gc-events 或即時 WebSocket，記 rule_id）與畫面上出現過的提示（`live-cue` 的 rule_id）。
 */
export type Recorded = {
  pcStates: string[][]
  dcLabels: string[]
  dcTypes: string[]
  wsTypes: string[]
  states: string[]
  counts: number[]
  wireCues: string[]
  screenCues: string[]
}

async function record(page: Page) {
  await page.addInitScript(() => {
    const rec: Recorded = { pcStates: [], dcLabels: [], dcTypes: [], wsTypes: [], states: [], counts: [], wireCues: [], screenCues: [] }
    ;(window as unknown as { __rec: Recorded }).__rec = rec
    const onEvent = (data: unknown) => {
      let ev: { type?: unknown; rule_id?: unknown } | null = null
      try {
        ev = JSON.parse(String(data))
      } catch {
        /* 不是 JSON */
      }
      if (ev?.type === 'cue') rec.wireCues.push(String(ev.rule_id))
      return ev
    }
    const Native = window.RTCPeerConnection
    // 只加監聽、不改行為：連線物件還是瀏覽器原生的
    window.RTCPeerConnection = class extends Native {
      constructor(config?: RTCConfiguration) {
        super(config)
        const states: string[] = []
        rec.pcStates.push(states)
        this.addEventListener('connectionstatechange', () => states.push(this.connectionState))
      }
      override createDataChannel(label: string, init?: RTCDataChannelInit) {
        const channel = super.createDataChannel(label, init)
        rec.dcLabels.push(label)
        channel.addEventListener('message', (e) => rec.dcTypes.push(String(onEvent(e.data)?.type ?? '?')))
        return channel
      }
    } as typeof RTCPeerConnection
    const NativeWs = window.WebSocket
    window.WebSocket = class extends NativeWs {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols)
        if (new URL(String(url), location.href).pathname.endsWith('/api/live/ws')) {
          this.addEventListener('message', (e) => {
            if (typeof e.data === 'string') rec.wsTypes.push(String(onEvent(e.data)?.type ?? '?'))
          })
        }
      }
    } as typeof WebSocket
    const seenCues = new Set<string>()
    new MutationObserver(() => {
      const state = document.querySelector('[data-testid="live-state"]')?.textContent
      if (state && rec.states.at(-1) !== state) rec.states.push(state)
      const raw = document.querySelector('[data-testid="live-count"]')?.textContent
      const count = raw == null ? NaN : Number(raw)
      if (Number.isFinite(count) && rec.counts.at(-1) !== count) rec.counts.push(count)
      for (const el of document.querySelectorAll('[data-testid="live-cue"]')) {
        const key = el.getAttribute('data-cue-key') ?? ''
        if (seenCues.has(key)) continue
        seenCues.add(key)
        rec.screenCues.push(el.getAttribute('data-rule-id') ?? '?')
      }
    }).observe(document, { subtree: true, childList: true, characterData: true })
  })
}

/**
 * 預期的提示（`GC_E2E_EXPECT_CUES`，逗號分隔的 rule_id，照出現順序；設成空字串＝這一組不該有提示）。
 * 沒設 ⇒ null：只比「後端送的」和「畫面顯示的」一致，提示內容記在證據裡。
 */
export function expectedCues(): string[] | null {
  const raw = process.env.GC_E2E_EXPECT_CUES
  if (raw === undefined) return null
  return raw
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
}

export const recorded = (page: Page) => page.evaluate(() => (window as unknown as { __rec: Recorded }).__rec)

/** 開頁前：設定切到 live、後端網址、示範碼、連線方式；裝好紀錄與 CORS 轉接。 */
export async function setupLiveBackend(page: Page, transport: string) {
  await page.addInitScript(
    ({ base, code, transport }) => {
      localStorage.setItem('gc.settings.mode', JSON.stringify('live'))
      localStorage.setItem('gc.settings.apiBase', JSON.stringify(base))
      localStorage.setItem('gc.settings.accessCode', JSON.stringify(code))
      localStorage.setItem('gc.live.settings', JSON.stringify({ transport, fps: 10, longEdge: 480 }))
    },
    { base: BACKEND, code: ACCESS_CODE, transport },
  )
  await record(page)
  await corsBridge(page)
}

/** 擋掉 offer 端點（當作指到不存在的位址）：WebRTC 一開始就連不上。 */
export async function blockOffer(page: Page) {
  await page.route(`${BACKEND}/api/live/rtc/offer`, (route) => route.abort('addressunreachable'))
}

/** 開始一組，回傳這一組的 live_id（POST /api/live/sessions 的回應）。 */
export async function startSet(page: Page): Promise<string> {
  const created = page.waitForResponse((r) => r.url() === `${BACKEND}/api/live/sessions` && r.request().method() === 'POST')
  await page.getByRole('button', { name: /^(Start|Start next set)$/ }).click()
  const res = await created
  expect(res.status()).toBe(201)
  return ((await res.json()) as { live_id: string }).live_id
}

/** C1f 的 LiveSession（`contracts/src/live.ts`）裡 e2e 用到的欄位。 */
export type BackendSession = Record<string, unknown> & {
  state: string
  transport: string | null
  stats: { received: number; dropped: number; fps: number }
}

/** 後端的場次狀態（從 Playwright 這端直接問後端，不經瀏覽器）。 */
export async function backendSession(page: Page, liveId: string): Promise<BackendSession> {
  const res = await page.request.get(`${BACKEND}/api/live/sessions/${liveId}`)
  expect(res.ok(), `GET /api/live/sessions/${liveId} → ${res.status()}`).toBe(true)
  return (await res.json()) as BackendSession
}

/** 場次狀態；後端已經不認得這個 live_id（C1f：不存在、過期或已結束可以回 404）就是 'gone'。 */
export async function sessionState(page: Page, liveId: string): Promise<string> {
  const res = await page.request.get(`${BACKEND}/api/live/sessions/${liveId}`)
  if (res.status() === 404) return 'gone'
  expect(res.ok(), `GET /api/live/sessions/${liveId} → ${res.status()}`).toBe(true)
  return ((await res.json()) as BackendSession).state
}

/** 後端收到幾張影格（LiveSession 的 stats.received）。 */
export const framesReceived = async (page: Page, liveId: string) => (await backendSession(page, liveId)).stats?.received ?? 0

export const num = async (page: Page, id: string) => Number(await page.getByTestId(id).textContent())

/** 打開「連線」那一塊，讀出所有數字（貼證據用）。 */
export async function statsText(page: Page): Promise<string> {
  const panel = page.getByTestId('live-stats')
  if (!(await panel.isVisible())) await page.getByText('Connection', { exact: true }).click()
  const rows = await panel.locator('dd').evaluateAll((dds) => dds.map((dd) => `${dd.getAttribute('data-testid')}=${dd.textContent}`))
  return rows.join(' ')
}

/** 證據：記在測試結果，也印到輸出（貼票用）。 */
export function note(testInfo: TestInfo, type: string, description: string) {
  testInfo.annotations.push({ type, description })
  console.log(`[${testInfo.title.slice(0, 24)}] ${type}: ${description}`)
}

/** 還在跑就按停止；這一組已經自己結束（set_end）就不用按。兩種都會結束後端的場次。 */
export async function stopIfRunning(page: Page) {
  const stop = page.getByRole('button', { name: 'Stop' })
  if (await stop.isVisible()) await stop.click()
}
