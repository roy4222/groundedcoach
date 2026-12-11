import { defineConfig, devices } from '@playwright/test'

// 兩個 project，都開本機 dev server（Worker 一起跑）：
// - mock：e2e/ 底下除了 *.live.spec.ts 的全部。
// - live：只有設了 E2E_LIVE_API_BASE 才有，只跑 *.live.spec.ts；
//   spec 自己把設定切到 live、apiBase 用這個值，通行碼讀 E2E_LIVE_ACCESS_CODE。
// 同一台機器上可能有別的 worktree 也開著 dev server：不沿用現成的，被占用就直接失敗；要換埠設 E2E_PORT。
const port = Number(process.env.E2E_PORT ?? 5173)
const baseURL = `http://localhost:${port}`
// 手機優先：預設 390 寬；要桌機尺寸的測試自己 test.use({ viewport })。
const browser = { ...devices['Desktop Chrome'], viewport: { width: 390, height: 844 }, baseURL }

export default defineConfig({
  testDir: './e2e',
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  // D8d4：對真後端跑時一次一支（後端同時只有一場，並行會互相把對方的場次關掉）
  ...(process.env.GC_E2E_BACKEND_URL ? { workers: 1 } : {}),
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: { trace: 'retain-on-failure' },
  projects: [
    { name: 'mock', testIgnore: /\.live\.spec\.ts$/, use: browser },
    // D8d4：即時整合測試用 GC_E2E_BACKEND_URL 指後端（票面指令），也開這個 project
    ...(process.env.E2E_LIVE_API_BASE || process.env.GC_E2E_BACKEND_URL
      ? [{ name: 'live', testMatch: /\.live\.spec\.ts$/, use: browser }]
      : []),
  ],
  webServer: {
    command: `npm run dev -- --port ${port} --strictPort`,
    url: baseURL,
    reuseExistingServer: false,
    timeout: 120_000,
  },
})
