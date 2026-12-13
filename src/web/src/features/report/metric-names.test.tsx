import { renderToStaticMarkup } from 'react-dom/server'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Session as SessionSchema } from '@contracts/session'
import sessionJson from '../../../../../contracts/fixtures/session/bicep_curl.json'
import type { Lang } from '@/lib/i18n'
import { metricName } from './format'
import repNumbers from './panels/rep_numbers'
import type { PanelCtx } from './panels'

// 細節的「這一下的數字」：把後端 metrics_meta 會出的每個指標 key 都渲染一次（PM 第 2 輪驗收第 2 項）。
// 語言用變數切換（同 cards.test.tsx 的寫法，只是不固定中文）。
let lang: Lang = 'zh'
vi.mock('@/lib/i18n', async (importOriginal) => {
  const i18n = await importOriginal<typeof import('@/lib/i18n')>()
  return { ...i18n, useLang: () => lang, useStrings: (s: Parameters<typeof i18n.pick>[0]) => i18n.pick(s, lang) }
})

/**
 * 後端的指標註冊表（counting/rep_metrics、counting/set_metrics 底下不以 _ 開頭的 .py）：
 * 一個檔一個指標寫 `NAME = "…"`、`UNIT = "…"`；一個檔多個寫 `Metric(name="…", unit="…", …)`。
 * 路徑從 src/web/src/features/report 往上 5 層是 repo 根目錄。
 */
const raw = (files: Record<string, string>) => Object.entries(files).filter(([path]) => !/\/_[^/]*\.py$/.test(path)).map(([, src]) => src)
const repPy = raw(import.meta.glob<string>('../../../../../src/groundedcoach/counting/rep_metrics/*.py', { eager: true, query: '?raw', import: 'default' }))
const setPy = raw(import.meta.glob<string>('../../../../../src/groundedcoach/counting/set_metrics/*.py', { eager: true, query: '?raw', import: 'default' }))

type Declared = { key: string; unit: string }
function declared(sources: string[]): Declared[] {
  const out: Declared[] = []
  for (const src of sources) {
    const name = /^NAME = "([a-z0-9_]+)"/m.exec(src)?.[1]
    const unit = /^UNIT = "([a-z_]+)"/m.exec(src)?.[1]
    if (name && unit) out.push({ key: name, unit })
    for (const m of src.matchAll(/Metric\(\s*name="([a-z0-9_]+)",\s*unit="([a-z_]+)"/g)) out.push({ key: m[1]!, unit: m[2]! })
  }
  return out
}
const repMetrics = declared(repPy)
const setMetrics = declared(setPy)

/** 後端寫進 session 的樣子：label 就是 key（rep_metrics Metric.meta()）。值都給數字，null 的情況另外測。 */
const meta = ({ key, unit }: Declared) => ({ key, label: key, unit, description: `${key} (from the backend registry)`, null_reason: null })
function backendSession(extra: Declared[] = []) {
  const s = structuredClone(sessionJson) as unknown as {
    metrics_meta: ReturnType<typeof meta>[]
    reps: { metrics: Record<string, number | null> }[]
    set_metrics: Record<string, number | null>
  }
  const reps = [...repMetrics, ...extra]
  s.metrics_meta = [...reps, ...setMetrics].map(meta)
  for (const r of s.reps) r.metrics = Object.fromEntries(reps.map((m, i) => [m.key, 1 + i]))
  s.set_metrics = Object.fromEntries(setMetrics.map((m, i) => [m.key, 1 + i]))
  return SessionSchema.parse(s)
}

const ctx = (session: ReturnType<typeof backendSession>, warnings: PanelCtx['warnings'] = []) =>
  ({ session, report: null, reportState: 'ok', series: null, exerciseName: null, warnings, playhead: { rep: 1, selectRep: () => {} } }) as unknown as PanelCtx
const text = (html: string) => html.replace(/<[^>]+>/g, '\n').replace(/\n\s*\n+/g, '\n').trim()
const render = (c: PanelCtx) => text(renderToStaticMarkup(<repNumbers.Component ctx={c} />))

/** 中文介面不能有的代號（驗收寫的 regex）；英文介面不能有 snake_case。 */
const ZH_CODE = /[a-z]+_[a-z_]+/
const SNAKE = /\b[a-z][a-z0-9]*_[a-z0-9_]+\b/

describe('細節的指標名稱：後端 metrics_meta 的每個 key（label 等於 key）', () => {
  beforeEach(() => {
    lang = 'zh'
  })

  it('真的讀到後端的指標註冊表（每下、每組都有；包含 PM 截圖上的 5 個）', () => {
    expect(repPy.length).toBeGreaterThanOrEqual(4)
    expect(setPy.length).toBeGreaterThanOrEqual(1)
    const keys = [...repMetrics, ...setMetrics].map((m) => m.key)
    for (const key of ['rom_deg', 'rom_pct_of_first', 'lr_diff_deg', 'tempo_concentric_sec', 'velocity_loss_pct']) expect(keys).toContain(key)
    expect(new Set(keys).size).toBe(keys.length)
  })

  it.each(['zh', 'en'] as const)('%s：每個 key 都有一格，名稱不是代號', (l) => {
    lang = l
    const session = backendSession()
    const html = renderToStaticMarkup(<repNumbers.Component ctx={ctx(session)} />)
    expect([...html.matchAll(/data-metric="([^"]+)"/g)].map((m) => m[1])).toEqual(repMetrics.map((m) => m.key))
    expect([...html.matchAll(/data-set-metric="([^"]+)"/g)].map((m) => m[1])).toEqual(setMetrics.map((m) => m.key))
    const shown = text(html)
    expect(shown).not.toMatch(l === 'zh' ? ZH_CODE : SNAKE)
    if (l === 'zh') expect(shown).not.toMatch(/[A-Za-z]{2,}/)
  })

  it('對照表沒有的 key：英文底線換空格（首字大寫），中文寫「這一項」', () => {
    const session = backendSession([{ key: 'e2e_hold_sec', unit: 'sec' }])
    lang = 'en'
    const en = render(ctx(session))
    expect(en).toContain('E2e hold sec')
    expect(en).not.toMatch(SNAKE)
    lang = 'zh'
    const zh = render(ctx(session))
    expect(zh).toContain('這一項')
    expect(zh).not.toMatch(ZH_CODE)
  })

  it('單位警告列的是名稱，不是 key（中英文）', () => {
    const warnings = [{ kind: 'unit', key: 'rom_deg', label: 'rom_deg', unit: 'cm' }] as PanelCtx['warnings']
    lang = 'en'
    expect(render(ctx(backendSession(), warnings))).toContain('Hidden because the unit is not one we can measure reliably: Range of motion')
    lang = 'zh'
    expect(render(ctx(backendSession(), warnings))).not.toMatch(ZH_CODE)
  })
})

describe('metricName', () => {
  it('英文：人看得懂的 label 照用；label 是代號就查英文對照表，再沒有底線換空格；首字大寫', () => {
    expect(metricName('rom_deg', 'Range of motion', 'en')).toBe('Range of motion')
    expect(metricName('rom_deg', 'rom_deg', 'en')).toBe('Range of motion')
    expect(metricName('rom_deg', 'some_other_code', 'en')).toBe('Range of motion')
    expect(metricName('rom_deg', null, 'en')).toBe('Range of motion')
    expect(metricName('e2e_hold_sec', 'e2e_hold_sec', 'en')).toBe('E2e hold sec')
    expect(metricName('e2e_hold_sec', 'Hold at top', 'en')).toBe('Hold at top')
  })

  it('中文：照對照表；表上沒有寫「這一項」，不放英文', () => {
    expect(metricName('rom_deg', 'rom_deg', 'zh')).toBe('幅度')
    expect(metricName('rom_deg', 'Range of motion', 'zh')).toBe('幅度')
    expect(metricName('e2e_hold_sec', 'Hold at top', 'zh')).toBe('這一項')
  })
})
