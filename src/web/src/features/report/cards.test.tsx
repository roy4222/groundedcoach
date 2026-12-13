import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { Report as ReportSchema } from '@contracts/report'
import { Session as SessionSchema } from '@contracts/session'
import reportJson from '../../../../../contracts/fixtures/report/with_undecidable.json'
import sessionJson from '../../../../../contracts/fixtures/session/bicep_curl.json'
import header from './panels/header'
import notVisible from './panels/not_visible'
import passRate from './panels/pass_rate'
import repChips from './panels/rep_chips'
import repList from './panels/rep_list'
import type { PanelCtx } from './panels'

// 伺服器渲染看畫面上的字；語言固定中文（同 hud.test.tsx）。
vi.mock('@/lib/i18n', async (importOriginal) => {
  const i18n = await importOriginal<typeof import('@/lib/i18n')>()
  return { ...i18n, useLang: () => 'zh', useStrings: (s: Parameters<typeof i18n.pick>[0]) => i18n.pick(s, 'zh') }
})

const report = ReportSchema.parse(structuredClone(reportJson))
const session = SessionSchema.parse(structuredClone(sessionJson))
const ctx = (over: Partial<PanelCtx> = {}) =>
  ({ session, report, reportState: 'ok', series: null, exerciseName: { en: 'Dumbbell biceps curl', zh: '啞鈴彎舉' }, playhead: { rep: null, selectRep: () => {} }, ...over }) as unknown as PanelCtx
const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()

describe('報告：看不到的項目（P0-4）', () => {
  it('骨架點量不到的項目（手腕彎曲、握法、肩胛上提的細節、負重）是中文，沒有英文字母', () => {
    const topics = ['wrist_flexion', 'grip_type', 'scapular_elevation_detail', 'load_kg', 'elbow_flare']
    const r = { ...report, cannot_judge: topics.map((topic) => ({ topic, reason: '這支影片判斷不了。' })) }
    const html = renderToStaticMarkup(<notVisible.Component ctx={ctx({ report: r })} />)
    const names = [...html.matchAll(/<span class="text-\[15px\] font-semibold">([^<]*)<\/span>/g)].map((m) => m[1])
    expect(names).toEqual(['手腕彎曲', '握法', '肩胛上提的細節', '負重（公斤）', '手肘外飄'])
    expect(text(html)).not.toMatch(/[A-Za-z]/)
  })
})

describe('報告：小卡與分數的標示（P1-9）', () => {
  it('要改的小卡：大數字後面緊跟「項要改」，下面一行是規則名', () => {
    const html = renderToStaticMarkup(<repChips.Component ctx={ctx()} />)
    const card5 = /<button[^>]*data-rep="5"[\s\S]*?<\/button>/.exec(html)![0]
    expect(text(card5)).toContain('2 項要改')
    expect(text(card5)).toContain('上臂晃動、下放太快')
    expect(text(card5)).not.toMatch(/[A-Za-z]/)
  })

  it('檢查通過率（ROY-782 搬進進階）下面寫怎麼算：通過幾項 ÷ 判得出幾項，看不到的不算（照 passCounts 的實際數字）', () => {
    const html = renderToStaticMarkup(<passRate.Component ctx={ctx()} />)
    expect(html).toContain('data-rate="87"')
    const note = /data-testid="pass-rate-note"[^>]*>([^<]*)</.exec(html)![1]
    expect(note).toBe('每一下的每條規則算一項檢查：通過 13 項 ÷ 判得出的 15 項；看不到的 9 項不算。')
  })
})

describe('總結頁（ROY-782）', () => {
  it('最上面：這組分數（每一下滿分 100、錯一項扣 5 分、取平均）＋一段 3 句的總結，不標查核、沒有秒數和角度', () => {
    const html = renderToStaticMarkup(<header.Component ctx={ctx()} />)
    // with_undecidable：第 1–3 下 100、第 4 下 100（身體看不清楚不扣）、第 5 下錯 2 項 90、第 6 下 100 → 590 / 6
    // 要改：上臂晃動、下放太快都錯 1 下，平手時下一組的重點（下放太快）先；做得好不重複要改的規則
    expect(html).toContain('data-score="98"')
    const summary = /data-testid="summary"[^>]*>([^<]*)</.exec(html)![1]!
    expect(summary).toBe('動作蠻標準的，身體很穩。不過放下時慢一點，控制住。下一組先休息 1 分半，加油！')
    expect(text(html)).not.toMatch(/查核|已查核|未查核|攔下/)
    expect(text(html)).not.toMatch(/\d\s*秒|°/)
    expect(html).not.toContain('pass-rate-note')
  })

  it('報告格式有誤、還在準備：寫在最上面（AI 教練收進進階後不能跟著藏起來），沒有分數', () => {
    const invalid = renderToStaticMarkup(<header.Component ctx={ctx({ report: null, reportState: 'invalid' })} />)
    expect(invalid).toContain('data-testid="report-invalid"')
    expect(invalid).toContain('data-score=""')
    expect(invalid).not.toContain('data-testid="summary"')
    const missing = renderToStaticMarkup(<header.Component ctx={ctx({ report: null, reportState: 'missing' })} />)
    expect(text(missing)).toContain('報告還在準備。')
  })

  it('逐下列表：第幾下、分數、做對或要改（教練的話，不露代號）；沒計入的寫「沒算」', () => {
    const html = renderToStaticMarkup(<repList.Component ctx={ctx()} />)
    const row = (n: number) => text(new RegExp(`<li[^>]*data-rep-row="${n}"[\\s\\S]*?</li>`).exec(html)![0])
    expect(row(1)).toBe('第 1 下 100 做對了')
    expect(row(5)).toBe('第 5 下 90 要改：手肘貼緊身體，不要往前甩；放下時慢一點，控制住')
    expect(row(7)).toBe('第 7 下 — 沒算')
    expect(text(html)).not.toMatch(/[a-z]+_[a-z]+/)
  })
})
