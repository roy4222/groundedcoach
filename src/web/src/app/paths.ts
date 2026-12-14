import { generatePath } from 'react-router'

/**
 * 全站路徑：先全部列好，之後的畫面票不改這個檔。
 * 畫面之間用這裡的常數連結（`<Link to={toPath(PATHS.report, { sessionId })}>`），不互相 import。
 * 動作用查詢字串帶（`?exercise=bicep_curl`），路徑只放資料的代號；
 * 例外是「先選動作」的頁（即時、上傳）：路徑參數可省略，沒帶時顯示選動作畫面（`toPath(PATHS.live)` → `/live`）。
 */
export const PATHS = {
  home: '/',
  profile: '/profile',
  exercise: '/exercise/:exerciseId',
  setup: '/setup',
  capture: '/capture',
  /** 舊網址 `/upload?exercise=x` 由上傳頁轉到 `/upload/x` */
  upload: '/upload/:exerciseId?',
  job: '/job/:jobId',
  /** 分析畫面（一組訓練的報告） */
  report: '/report/:sessionId',
  /** Agent 流程紀錄：一個工作的每一次 MCP 呼叫（ROY-787） */
  agentLog: '/agent-log/:jobId',
  /** AI 流程紀錄的入口頁：最近一組即時、最近的分析、其他 MCP 呼叫（ROY-796，左邊導覽列的入口） */
  agentLogHome: '/agent-log',
  history: '/history',
  weekly: '/weekly',
  /** 即時訓練（T4 註冊） */
  live: '/live/:exerciseId?',
  stream: '/stream/:exerciseId?',
  /** 動作庫（T6a 註冊） */
  exercises: '/exercises',
  preview: '/preview',
  probe: '/probe',
  settings: '/settings',
} as const

export type AppPath = (typeof PATHS)[keyof typeof PATHS]

/** 填路徑參數：`toPath(PATHS.job, { jobId })`。 */
export const toPath = generatePath
