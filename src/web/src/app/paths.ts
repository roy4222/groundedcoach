import { generatePath } from 'react-router'

/**
 * 全站路徑：先全部列好，之後的畫面票不改這個檔。
 * 畫面之間用這裡的常數連結（`<Link to={toPath(PATHS.report, { sessionId })}>`），不互相 import。
 * 動作用查詢字串帶（`?exercise=bicep_curl`），路徑只放資料的代號。
 */
export const PATHS = {
  home: '/',
  profile: '/profile',
  exercise: '/exercise/:exerciseId',
  setup: '/setup',
  capture: '/capture',
  upload: '/upload',
  job: '/job/:jobId',
  /** 分析畫面（一組訓練的報告） */
  report: '/report/:sessionId',
  history: '/history',
  weekly: '/weekly',
  live: '/live',
  preview: '/preview',
  probe: '/probe',
  settings: '/settings',
} as const

export type AppPath = (typeof PATHS)[keyof typeof PATHS]

/** 填路徑參數：`toPath(PATHS.job, { jobId })`。 */
export const toPath = generatePath
