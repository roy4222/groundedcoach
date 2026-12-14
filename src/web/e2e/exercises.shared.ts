/// <reference lib="dom" />
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { Page } from '@playwright/test'

/**
 * 總覽、紀錄、動作庫的 e2e 共用（ROY-765）。
 *
 * 真後端的目錄是 5 個可用動作＋ lunge、squat、wall_push_up 即將推出；mock 的範例檔（contracts/fixtures/catalog/exercises.json）只有彎舉可用
 * （合約測試定死）。要驗「5 張卡」就照後端 catalog.entries() 的規則，從動作資料夾組出真後端會回的目錄，用 page.route 回給畫面
 * （同 figure.spec.ts 的做法）。
 */

export type Text = { en: string; zh: string }
export type Entry = {
  id: string
  status: string
  name: Text
  motion_id: string | null
  common_errors: { rule_id: string; label: Text }[]
  camera: { views: string[] } | null
}
export type Session = {
  session_id: string
  created_at: string
  workout_date: string
  exercise: string
  set_index: number
  reps_counted: number
  top_errors: string[]
  report_available: boolean
}

const EXERCISES = join(import.meta.dirname, '../../groundedcoach/exercises')
const HISTORY = join(import.meta.dirname, '../../../contracts/fixtures/history')

/** 同 src/groundedcoach/exercises/catalog.py 的 entries()：有 rules.json 的資料夾（排序），有 catalog.json 用它，沒有就是 coming_soon。 */
export function backendCatalog(): { exercises: Entry[] } {
  const ids = readdirSync(EXERCISES, { withFileTypes: true })
    .filter((d) => d.isDirectory() && existsSync(join(EXERCISES, d.name, 'rules.json')))
    .map((d) => d.name)
    .sort()
  const entry = (id: string): Entry => {
    const file = join(EXERCISES, id, 'catalog.json')
    if (existsSync(file)) return { id, ...JSON.parse(readFileSync(file, 'utf8')) }
    const empty = { camera: null, cues: [], common_errors: [], rest_sec_by_level: null, motion_id: null }
    return { id, name: { en: id, zh: id }, status: 'coming_soon', ...empty }
  }
  return { exercises: ids.map(entry) }
}

/** 畫面打 /api/exercises 時回真後端的目錄。 */
export async function serveBackendCatalog(page: Page) {
  const catalog = backendCatalog()
  await page.route('**/api/exercises', (route) => route.fulfill({ json: catalog }))
  return catalog
}

/** 合約的紀錄範例檔（contracts/fixtures/history/<user>.json）的 sessions：新到舊。 */
export const historyFixture = (user: string): Session[] =>
  JSON.parse(readFileSync(join(HISTORY, `${user}.json`), 'utf8')).sessions

/** 在 app 開起來之前就把設定寫進瀏覽器（userId、語言）。 */
export async function useSettings(page: Page, settings: Record<string, string>) {
  await page.addInitScript((s) => {
    for (const [key, value] of Object.entries(s)) localStorage.setItem(`gc.settings.${key}`, JSON.stringify(value))
  }, settings)
}

export function collectErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  return errors
}

/** 中文介面不能露出英文代號：頁面主要內容的字裡不能有動作代號或規則代號（例 bicep_curl、upper_arm_swing、squat）。 */
export async function codesOnPage(page: Page, codes: string[]): Promise<string[]> {
  const text = await page.locator('main').innerText()
  return codes.filter((code) => new RegExp(`(^|[^a-z_])${code}([^a-z_]|$)`, 'i').test(text))
}

/** 截圖用：捲回頂端、等小人畫好（有動作檔的才會 ready）。 */
export async function screenshot(page: Page, path: string) {
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path, fullPage: true })
}
