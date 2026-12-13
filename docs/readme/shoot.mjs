/**
 * 重拍 README 的截圖（ROY-777）：mock 模式、本機 dev server、桌面 1440×900（動作庫拍整頁），存成 docs/readme/*.png（每張 ≤ 400 KB）。
 *
 *   node docs/readme/shoot.mjs              自己開 dev server（埠 5779，可用 SHOOT_PORT 換），拍完關掉
 *   node docs/readme/shoot.mjs --base URL   用已經開著的 dev server（例 http://localhost:5173）
 *   node docs/readme/shoot.mjs live report  只拍指定的幾張（live｜exercises｜upload｜report）
 *
 * 前置（一次）：
 *   npm --prefix src/web ci && (cd src/web && npx playwright install chromium)
 *   node src/web/scripts/pose-assets.ts --sample   即時頁的範例片模式要 wasm、模型、Kimmerle 範例片（CC BY）
 *   uv sync                                         壓 PNG 用專案環境裡的 Pillow
 *
 * - 影片只用 Kimmerle 的 CC BY 側面彎舉片（畫面上有署名「影片：David Kimmerle（CC BY）」）或 mock 骨架；不用其他人的影片。
 * - 報告頁：mock 沒有影片檔，畫面改顯示骨架動畫與關鍵幀（不用真人影片）。
 * - 動作庫（/exercises）：mock 的目錄範例只有彎舉可用，這張改回真後端的目錄（照 src/groundedcoach/exercises 組），5 張卡都有 3D 小人。
 * - 結束碼：0 全部拍好；1 有一張失敗（訊息寫是哪一張）；2 用法錯誤。
 */
import { spawn, spawnSync } from 'node:child_process'
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const repo = resolve(here, '../..')
const web = join(repo, 'src/web')
const VIEWPORT = { width: 1440, height: 900 }
const MAX_BYTES = 400 * 1024
const SHOTS = ['live', 'exercises', 'upload', 'report']
const FULL_PAGE = new Set(['exercises'])

const args = process.argv.slice(2)
let base = null
let usage = false
const only = []
for (let i = 0; i < args.length; i++) {
  if (args[i] === '--base') base = args[++i] ?? ''
  else if (args[i].startsWith('--') || !SHOTS.includes(args[i])) usage = true
  else only.push(args[i])
}
if (usage || base === '') {
  console.error(`usage: node docs/readme/shoot.mjs [--base URL] [${SHOTS.join('|')} ...]`)
  process.exit(2)
}
const wanted = only.length ? only : SHOTS

// Playwright 裝在 src/web：從那裡解析
const requireWeb = createRequire(join(web, 'package.json'))
const { chromium } = requireWeb('@playwright/test')

/** 自己開 dev server（獨立的行程群組，結束時整群關掉：vite 底下還有 Worker 的行程）。 */
async function startServer() {
  const port = Number(process.env.SHOOT_PORT ?? 5779)
  const url = `http://localhost:${port}`
  const child = spawn('npm', ['run', 'dev', '--', '--port', String(port), '--strictPort'], { cwd: web, detached: true, stdio: ['ignore', 'pipe', 'pipe'] })
  let log = ''
  child.stdout.on('data', (d) => (log += d))
  child.stderr.on('data', (d) => (log += d))
  const deadline = Date.now() + 120_000
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error(`dev server exited (${child.exitCode}):\n${log}`)
    try {
      if ((await fetch(url)).ok) return { url, stop: () => process.kill(-child.pid, 'SIGTERM') }
    } catch {
      // 還沒起來
    }
    await new Promise((r) => setTimeout(r, 500))
  }
  process.kill(-child.pid, 'SIGTERM')
  throw new Error(`dev server not ready in 120 s:\n${log}`)
}

/** 每張圖先存原始 PNG，再用 Pillow 轉 256 色調色盤（不抖色）壓到 400 KB 以下。 */
function compress(file) {
  const code = [
    'import sys',
    'from PIL import Image',
    'p = sys.argv[1]',
    'im = Image.open(p).convert("RGB")',
    'im.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(p, optimize=True)',
  ].join('\n')
  const r = spawnSync('uv', ['run', '--no-sync', 'python', '-c', code, file], { cwd: repo, stdio: 'inherit' })
  if (r.status !== 0) throw new Error(`compress failed for ${file} (rc=${r.status})`)
  const size = statSync(file).size
  if (size > MAX_BYTES) throw new Error(`${file} is ${(size / 1024).toFixed(0)} KB > 400 KB`)
  return size
}

/** 真後端會回的動作目錄（同 src/groundedcoach/exercises/catalog.py 的 entries()、e2e/exercises.shared.ts）。 */
function backendCatalog() {
  const dir = join(repo, 'src/groundedcoach/exercises')
  const ids = readdirSync(dir, { withFileTypes: true })
    .filter((d) => d.isDirectory() && existsSync(join(dir, d.name, 'rules.json')))
    .map((d) => d.name)
    .sort()
  const entry = (id) => {
    const file = join(dir, id, 'catalog.json')
    if (existsSync(file)) return { id, ...JSON.parse(readFileSync(file, 'utf8')) }
    return { id, name: { en: id, zh: id }, status: 'coming_soon', camera: null, cues: [], common_errors: [], rest_sec_by_level: null, motion_id: null }
  }
  return { exercises: ids.map(entry) }
}

/** 每張圖：瀏覽器設定（localStorage）＋怎麼走到要拍的畫面。 */
const SCENES = {
  async live(page, origin) {
    // 範例片模式：Kimmerle 側面彎舉（CC BY）在瀏覽器裡跑骨架、數次數。拍組中（第 5 下之後）：
    // 片尾是白底片頭卡、沒有人，等整組送完才拍會只剩「找不到人」
    await page.goto(`${origin}/live/bicep_curl`)
    await page.getByRole('button', { name: '範例' }).click()
    await page.waitForFunction(
      () => document.querySelectorAll('[data-testid="live-reps"] [data-rep]').length >= 5 && !document.querySelector('[data-testid="live-stage-msg"]'),
      null,
      { timeout: 120_000 },
    )
    await page.waitForTimeout(600)
  },
  async exercises(page, origin) {
    // mock 的目錄範例只有彎舉可用；動作庫照真後端的目錄拍（5 個可用動作，各有 3D 小人），同 e2e/exercises.shared.ts
    await page.route('**/api/exercises', (route) => route.fulfill({ json: backendCatalog() }))
    await page.goto(`${origin}/exercises`)
    const available = backendCatalog().exercises.filter((e) => e.status === 'available').length
    await page.waitForFunction(
      (n) => document.querySelectorAll('[data-figure] [data-testid="exercise-preview"][data-state="ready"]').length >= n,
      available,
      { timeout: 60_000 },
    )
    await page.waitForTimeout(800)
  },
  async upload(page, origin) {
    await page.goto(`${origin}/upload/bicep_curl`)
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(500)
  },
  async report(page, origin) {
    await page.goto(`${origin}/report/demo-bicep-0001`)
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(1500)
  },
}

let server = null
let rc = 0
try {
  if (!base) server = await startServer()
  const origin = base ?? server.url
  const browser = await chromium.launch()
  try {
    for (const name of wanted) {
      const context = await browser.newContext({ viewport: VIEWPORT, deviceScaleFactor: 1 })
      // 中文介面、同意送雲端（範例片才會送給 mock 的 AI 教練）、固定的使用者代號（不跳背景表單）
      await context.addInitScript(() => {
        const set = (k, v) => localStorage.setItem(`gc.settings.${k}`, JSON.stringify(v))
        set('lang', 'zh')
        set('mode', 'mock')
        set('consentCloud', true)
        set('userId', 'readme_demo')
      })
      const page = await context.newPage()
      const file = join(here, `${name}.png`)
      try {
        await SCENES[name](page, origin)
        // 動作庫整頁拍（寬 1440）：視窗拉到整頁高再拍，5 張卡和即將推出卡都完整、固定的左側導覽也到底；其他照視窗 1440×900
        if (FULL_PAGE.has(name)) {
          const height = await page.evaluate(() => document.documentElement.scrollHeight)
          await page.setViewportSize({ width: VIEWPORT.width, height: Math.max(VIEWPORT.height, height) })
          await page.waitForTimeout(500)
        }
        await page.screenshot({ path: file })
        const size = compress(file)
        console.log(`ok: ${file} (${(size / 1024).toFixed(0)} KB)`)
      } catch (e) {
        rc = 1
        console.error(`shoot: ${name} failed: ${e instanceof Error ? e.message : e}`)
      } finally {
        await context.close()
      }
    }
  } finally {
    await browser.close()
  }
} catch (e) {
  rc = 1
  console.error(`shoot: ${e instanceof Error ? e.message : e}`)
} finally {
  server?.stop()
}
process.exit(rc)
