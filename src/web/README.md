# GroundedCoach 前端（src/web）

手機優先的網站，部署到 Cloudflare Workers：靜態資產加一個 Worker。這個資料夾是 ROY-637 用官方範本建的骨架。

## 需要

- Node 22.22 以上（`package.json` 的 `engines`；`.npmrc` 設了 `engine-strict`，版本不夠時 `npm ci` 直接失敗）。CI 用 Node 22。
- 下面的指令也可以在 repo 根目錄跑：`npm --prefix src/web <指令>`。

## 指令

| 指令 | 做什麼 |
|---|---|
| `npm ci` | 照 `package-lock.json` 裝。不要用 `npm install` 代替 |
| `npm run dev` | 開 `http://localhost:5173`，Worker 一起跑；`/api/*` 由 `worker/index.ts` 回 |
| `npm run build` | `tsc -b` 加 `vite build`，輸出到 `dist/` |
| `npm run lint` | oxlint（範本附的） |
| `npm run typecheck` | `tsc -b` |
| `npm test` | vitest：`src/**/*.test.ts(x)`、`worker/**/*.test.ts`；只跑一部分：`npm test -- src/lib` |
| `npm run e2e` | Playwright：`e2e/`；第一次先跑 `npx playwright install chromium` |
| `npm run cf-typegen` | 改了 `wrangler.jsonc` 後重產 `worker-configuration.d.ts` |

## 版面

| 路徑 | 放什麼 |
|---|---|
| `src/` | 畫面 |
| `src/components/ui/` | shadcn 產生的元件。要新元件用 shadcn CLI 加，不要手寫；會帶新相依的元件要改 `package.json`，另開票 |
| `src/lib/settings.ts` | 存在瀏覽器的設定（下一節） |
| `worker/index.ts` | Worker；`/api/*` 一律先進這裡（只給 mock 用） |
| `wrangler.jsonc` | Worker 設定：`/api/*` 先進 Worker，其他找不到的路徑回 SPA |
| `e2e/` | Playwright。`*.live.spec.ts` 打真後端，其餘接 mock |

別名寫在三處，要一起改：`vite.config.ts`（打包、vitest）、`tsconfig.app.json`（`src/`）、`tsconfig.worker.json`（`worker/`）。`tsconfig.json` 只放 `@`，給 shadcn CLI 讀。

| 別名 | 指到 |
|---|---|
| `@` | `src/web/src` |
| `@contracts` | repo 根目錄的 `contracts/src` |
| `@motions` | repo 根目錄的 `motions` |

`zod` 只用 web 這份：vite 設了 `dedupe`（contracts 與 web 都 import 時只打包一份），兩個 tsconfig 的 `paths` 也把 `zod` 指到 `src/web/node_modules/zod`（CI 只裝 web 的相依，contracts 的 import 才找得到）。

## 設定（`src/lib/settings.ts`）

- `getSetting(key)`、`setSetting(key, value)`、`subscribe(listener)`（回傳取消函式，可直接給 `useSyncExternalStore`）。
- 鍵：`mode`（`mock`｜`live`｜`replay`，預設 `mock`）、`apiBase`、`accessCode`、`lang`（`en`｜`zh`，預設 `en`）、`userId`。
- 存在 `localStorage`，鍵名 `gc.settings.<鍵>`，值是 JSON。讀到壞值回預設值；別的分頁改了也會通知。

## 外掛點（ROY-657）：畫面票只新增檔

| 加什麼 | 放哪裡 | 格式 |
|---|---|---|
| 一個畫面 | `src/features/<畫面>/route.tsx` | 預設匯出 `{path, Component, nav?}`；`path` 用 `app/paths.ts` 的常數；`Component` 用 `lazy()` |
| 畫面的字串 | `src/features/<畫面>/strings.ts` | `defineStrings({en, zh})`，英文是正本；`useStrings(strings)` 取；鍵缺漏時 `npm test` 會紅 |
| 全域浮層 | `src/features/<畫面>/global.tsx` | 預設匯出元件，每頁都渲染 |
| 設定頁區塊 | `src/features/settings/sections/<名>.tsx` | 預設匯出元件；`export const order = 數字` 排序 |
| 資料來源 | `src/lib/api/sources/<模式>.ts` | 預設匯出 `Source`（`mode`、`base()`、`headers()`、選填 `fetch`） |

- 畫面之間不互相 import：連結用 `PATHS`／`toPath()`，通知用 `lib/events.ts` 的 `emit`／`on`（`set_end`、`job_done`）。
- 顏色、字級、間距只用 `src/app/tokens.css` 的變數（`bg-(--gc-surface)`）；判斷狀態用 `app/Status.tsx`（顏色＋圖示＋文字）。
- 打後端只用 `lib/api`：`api.get('/api/jobs/{job_id}', { params })`、`useJob(jobId)`、`uploadWithProgress(file, fields, onProgress)`、`getTimings()`。路徑用合約的樣板；回應照合約驗過才回，不合丟 `ContractError`（帶 schema 名與 `$.欄位` 路徑）；10 秒沒回應丟 `ApiError`（`code: 'unreachable'`）。

## E2E

- `mock`：預設 390×844 的 Chromium，開本機 dev server。要桌機尺寸的測試自己 `test.use({ viewport })`。
- `live`：有設 `E2E_LIVE_API_BASE`（或 `GC_E2E_BACKEND_URL`）才有，只跑 `*.live.spec.ts`；通行碼讀 `E2E_LIVE_ACCESS_CODE`（或 `GC_E2E_ACCESS_CODE`）。
- dev server 不沿用現成的；5173 被占用就換埠：`E2E_PORT=5180 npm run e2e`。

## 接真後端（D8b1）

- 手機：設定頁「真後端」填後端網址與示範碼，按「測試連線」（打 `/api/health` 顯示主機名與 commit，再帶示範碼確認守門收不收），資料來源選「真後端」。網址與示範碼只存在那支手機的瀏覽器；repo 只寫佔位網址。
- 真後端模式下每 3 秒問一次 `/api/health`，連不上（或入口回 5xx）10 秒內跳提示，可以一鍵「改用重播」。提示由 `features/replay/global.tsx` 掛上（全域浮層），`App.tsx` 不用改。
- e2e（`*.live.spec.ts`，live project）：後端的 CORS 要允許 dev server 的來源（`GC_CORS_ORIGINS=http://localhost:<E2E_PORT>`）。

```bash
GC_E2E_BACKEND_URL=http://localhost:<port> GC_E2E_ACCESS_CODE=<示範碼> npm --prefix src/web run e2e -- e2e/slice.live.spec.ts
#   GC_E2E_VIDEO=<影片>（預設用程式產生的彩條；要曲線與骨架有資料就給真的動作影片）、GC_E2E_TIMEOUT_S（預設 300）
#   GC_E2E_BACKEND_URL／GC_E2E_ACCESS_CODE 跟 CI 用的 E2E_LIVE_API_BASE／E2E_LIVE_ACCESS_CODE 同義
```

## 重播（D8b1）

- 紀錄放 `public/replay/<run>/`：`manifest.json`（`source`、`recorded_at`、`backend_commit`、`exercise`、`responses[]` 的路徑／狀態碼／相對時間／檔名、`media[]`）＋`responses/` 每個回應原樣一個檔；`public/replay/index.json` 的 `default` 是預設播哪場。
- 錄一場（打真後端一次；示範碼用環境變數，不寫在參數）：

```bash
GC_API_TOKEN=<示範碼> node src/web/scripts/record-replay.mjs --base <網址> --video <影片> [--note <說明>] [--keep-media]
```

- 存檔前掃每個回應：有示範碼、內網位址、tailnet 網域就整場不存；健康檢查的主機名改成 `redacted`（記在 `redactions`）。影片與關鍵幀預設不存（關鍵幀放占位圖）；入鏡的人同意才加 `--keep-media`，影片檔不進 repo。
- 播：`/replay` 頁看這場的日期與 commit → 開始重播 → 分析中 → 分析畫面，進度照錄的時間出現；每一頁都有 REPLAY 標籤、日期、commit。`source` 不是 `live-backend` 的紀錄拒絕載入並寫原因。
- e2e：`npm --prefix src/web run e2e -- e2e/replay.spec.ts`（不需要後端）。

## CI（`.github/workflows/web.yml`）

| job | 做什麼 | 什麼時候真的跑 |
|---|---|---|
| contracts | `npm ci`、typecheck（有才跑）、test | 有 `contracts/package.json` 時 |
| web | `npm ci`、typecheck、lint、test、build | 一律 |
| e2e-mock | Playwright 的 `mock` | 一律 |
| e2e-live | Playwright 的 `live` | 有 `*.live.spec.ts` 時；要 Roy 先設 repo variable `E2E_LIVE_API_BASE` 與 secret `E2E_LIVE_ACCESS_CODE` |

PR 改到 `src/web/`、`contracts/`、`motions/` 或 `web.yml` 時觸發。

## 共用檔

`package.json`、`vite.config.ts`、`.github/workflows/web.yml` 由 ROY-637 定。之後的前端票不改這三個檔；要改另開票。

## 部署（H7 做；要 Roy 本人）

1. Roy 登入 Cloudflare：`npx wrangler login`。
2. `npm --prefix src/web run deploy`（先 build，再 `wrangler deploy`；Worker 名稱是 `wrangler.jsonc` 的 `name`）。
3. 部署後開 `<網址>/api/` 要回 JSON；開一個不存在的路徑要回首頁。

`@cloudflare/vite-plugin` 鎖在 1.x（範本釘 `^1.72.1`）。2.x 的設定檔與部署指令都換了，要升級另開票。

## 這個骨架怎麼產生的

1. 在 `src/` 底下跑 create-cloudflare 2.76.0：`web --framework=react --platform=workers --variant=react-ts --no-deploy --no-git --no-open --no-auto-update --no-agents`。
2. 手改：加 Tailwind 4（tailwindcss、@tailwindcss/vite 4.3.5）與 `@` 別名。
3. shadcn 4.24.1：`init --base radix --preset nova --no-monorepo -y`，再 `add button card input label select tabs badge dialog table progress -y`。
4. `npm install`：react-router 8.5.4、zod 4.6.7、three 0.187.0（釘死）；dev：vitest 5.1.2、@playwright/test 1.66.0、@types/three 0.187.0。

手改過的檔（其餘都是產生檔，不要手改）：`package.json`（scripts、engines；`package-lock.json` 只因此多了 engines）、`src/index.css`（shadcn init 前換成只 import tailwindcss，之後的內容是 shadcn 寫的）、`.npmrc`、`vite.config.ts`、`tsconfig.json`、`tsconfig.app.json`、`tsconfig.node.json`、`tsconfig.worker.json`、`wrangler.jsonc`、`.gitignore`、`README.md`、`playwright.config.ts`、`e2e/smoke.spec.ts`、`src/lib/settings.ts`、`src/lib/settings.test.ts`，加上 repo 根目錄的 `.github/workflows/web.yml`。
