import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { Report as ReportSchema } from '@contracts/report'
import allVerified from '../../../../../contracts/fixtures/report/all_verified.json'
import { LivePanel } from './LivePanel'
import type { SessionSnapshot } from './session'
import type { CoachState } from './useCoach'

// vitest 跑在 Node、沒有 DOM：用伺服器渲染看面板上的字（同 components/hud/hud.test.tsx，讀語言換成固定中文）。
vi.mock('@/lib/i18n', async (importOriginal) => {
  const i18n = await importOriginal<typeof import('@/lib/i18n')>()
  return { ...i18n, useLang: () => 'zh' as const, useStrings: (s: Parameters<typeof i18n.pick>[0]) => i18n.pick(s, 'zh') }
})

const snap = (fps: number, state: SessionSnapshot['state'] = 'live'): SessionSnapshot => ({
  state,
  error: null,
  analysis: null,
  times: [],
  now: 0,
  countdown: null,
  recording: false,
  stats: { fps, msPerFrame: 200, delegate: 'GPU' },
  size: null,
})
const render = (s: SessionSnapshot, coach: CoachState = { phase: 'idle' }) =>
  renderToStaticMarkup(
    <MemoryRouter>
      <LivePanel exercise="bicep_curl" name="啞鈴二頭彎舉" snap={s} coach={coach} consent={null} bubble={{ tone: 'info', kind: 'idle', text: '準備好就開始' }} />
    </MemoryRouter>,
  )
const LOW = '幀率太低，即時次數僅供參考'

describe('即時面板：幀率太低時分數旁邊直接提示（不用打開齒輪選單，ROY-764 驗收第 7 項）', () => {
  it('骨架跑起來、每秒 5 幀 → 分數區塊裡有提示', () => {
    const html = render(snap(5))
    expect(html).toContain('data-testid="live-low-fps-note"')
    expect(html).toContain(LOW)
    // 在分數區塊（live-score）裡、AI 教練之前
    expect(html.indexOf(LOW)).toBeGreaterThan(html.indexOf('data-testid="live-score"'))
    expect(html.indexOf(LOW)).toBeLessThan(html.indexOf('data-testid="live-coach"'))
  })

  it('每秒 24 幀、或骨架模型還在載入 → 沒有提示', () => {
    expect(render(snap(24))).not.toContain(LOW)
    expect(render(snap(5, 'starting'))).not.toContain(LOW)
  })

  it('查核結果回來、分數換成檢查通過率 → 不再提示（畫面上已經不是即時次數）', () => {
    const report = ReportSchema.parse(structuredClone(allVerified))
    const html = render(snap(5), { phase: 'done', reps: 3, sessionId: 's1', report, problem: null })
    expect(html).toContain('data-source="verified"')
    expect(html).not.toContain(LOW)
  })
})
