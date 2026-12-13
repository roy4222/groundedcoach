/// <reference types="vitest/config" />
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

import { cloudflare } from "@cloudflare/vite-plugin";
import { poseModelsIn } from './scripts/pose-models.ts'

// 前端在 src/web；合約（contracts/）與動作檔（motions/）放 repo 根目錄，前後端共用。
const repoRoot = path.resolve(import.meta.dirname, '../..')

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss(), cloudflare()],
  define: {
    // 即時頁齒輪選單只列實際有檔的姿勢模型（逗號分隔）；開 dev server、建置時掃一次 public/pose/models
    'import.meta.env.VITE_POSE_MODELS': JSON.stringify(poseModelsIn(path.join(import.meta.dirname, 'public')).join(',')),
  },
  resolve: {
    alias: {
      '@contracts': path.join(repoRoot, 'contracts/src'),
      '@motions': path.join(repoRoot, 'motions'),
      '@': path.resolve(import.meta.dirname, 'src'),
    },
    // contracts 與 web 都 import zod：一律用 web 這份，只打包一次。
    dedupe: ['zod'],
  },
  server: {
    // 只多開放兩個共用資料夾給 dev server 讀，不開整個 repo。
    fs: {
      allow: [import.meta.dirname, path.join(repoRoot, 'contracts'), path.join(repoRoot, 'motions')],
    },
  },
  test: {
    // e2e/ 是 Playwright 的，不給 vitest 收。
    include: ['src/**/*.test.{ts,tsx}', 'worker/**/*.test.ts'],
  },
})
