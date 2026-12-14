import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Report as ReportSchema } from '@contracts/report'
import allVerified from '../../../../../contracts/fixtures/report/all_verified.json'
import { CUES, WHY } from '@/lib/coach/cues'
import { EXERCISES } from '@/lib/live/exercises'
import { setLivePageOpen } from '@/lib/live/liveLog'
import type { ExerciseId, Outcome, Rep } from '@/lib/live/types'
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
  clockFrom: null,
  countdown: null,
  recording: false,
  stats: { fps, msPerFrame: 200, delegate: 'GPU' },
  size: null,
})
const render = (s: SessionSnapshot, coach: CoachState = { phase: 'idle' }) =>
  renderToStaticMarkup(
    <MemoryRouter>
      <LivePanel exercise="bicep_curl" name="啞鈴二頭彎舉" snap={s} coach={coach} consent={null} />
    </MemoryRouter>,
  )
const LOW = '幀率太低，即時次數僅供參考'

describe('即時面板：幀率太低時分數旁邊直接提示（不用打開齒輪選單，ROY-764 驗收第 7 項）', () => {
  it('骨架跑起來、每秒 5 幀 → 分數區塊裡有提示', () => {
    const html = render(snap(5))
    expect(html).toContain('data-testid="live-low-fps-note"')
    expect(html).toContain(LOW)
    // 在分數區塊（live-score）裡、每下小卡之前（ROY-781：教練移到面板最上面，由頁面放）
    expect(html.indexOf(LOW)).toBeGreaterThan(html.indexOf('data-testid="live-score"'))
    expect(html.indexOf(LOW)).toBeLessThan(html.indexOf('data-testid="live-reps"'))
  })

  it('每秒 24 幀、或骨架模型還在載入 → 沒有提示', () => {
    expect(render(snap(24))).not.toContain(LOW)
    expect(render(snap(5, 'starting'))).not.toContain(LOW)
  })

  it('查核結果回來、分數換成查核後的分數 → 不再提示（畫面上已經不是即時次數）', () => {
    const report = ReportSchema.parse(structuredClone(allVerified))
    const html = render(snap(5), { phase: 'done', reps: 3, sessionId: 's1', report, problem: null })
    expect(html).toContain('data-source="verified"')
    expect(html).not.toContain(LOW)
  })
})

/** 一下彎舉：下放 lower 秒、slow 給的 outcome；幅度 45°→175°。 */
function curlRep(i: number, lower: number, slow: Outcome = 'ok'): Rep {
  const value: Record<string, number> = { min_angle: 45, max_angle: 175, upper_arm_swing: 10, trunk_sway: 3, eccentric_sec: lower }
  const checks = EXERCISES.bicep_curl.checks.map((c) => ({ ...c, value: value[c.metric], outcome: c.id === 'slow_lower' ? slow : ('ok' as Outcome) }))
  return { start: i * 4, top: i * 4 + 1, end: i * 4 + 1 + lower, checks, score: 100, rom: { min: 45, max: 175 } }
}
const withReps = (reps: Rep[], exercise: ExerciseId = 'bicep_curl'): SessionSnapshot => ({
  ...snap(24),
  analysis: { exercise, side: 'right', angle: [], stability: [], speed: [], reps, phase: null },
  now: reps.at(-1)!.end + 1,
})
const renderWith = (s: SessionSnapshot, props: Partial<Parameters<typeof LivePanel>[0]> = {}) =>
  renderToStaticMarkup(
    <MemoryRouter>
      <LivePanel exercise="bicep_curl" name="啞鈴二頭彎舉" snap={s} coach={{ phase: 'idle' }} consent={null} {...props} />
    </MemoryRouter>,
  )

describe('細節裡的速度、幅度、左右、趨勢、為什麼（ROY-796 C）', () => {
  it('這一下：幅度旁邊寫目標（照動作設定的主角度門檻，細節可以有數字）', () => {
    const html = renderWith(withReps([curlRep(0, 1.5)]))
    expect(html).toContain('data-testid="live-rep-range"')
    expect(html).toContain('目標：最小 &lt; 60°、最大 &gt; 150°')
  })

  it('整組趨勢：最近三下下放越來越快 → 寫趨勢句（沒填背景＝新手版本）；不到 3 下寫還看不出來', () => {
    expect(renderWith(withReps([curlRep(0, 1.5), curlRep(1, 1.2)]))).toContain('做滿三下才看得出趨勢')
    const html = renderWith(withReps([curlRep(0, 1.5), curlRep(1, 1.2), curlRep(2, 0.95)]))
    expect(html).toContain('data-testid="live-trend"')
    expect(html).toContain('data-trend="faster"')
    expect(html).toContain('最近放得有點快，下一下慢慢放就好')
  })

  it('這一下要改：寫錯在哪、為什麼、怎麼改（cues.ts 的固定句）', () => {
    const html = renderWith(withReps([curlRep(0, 0.5, 'fix')]))
    expect(html).toContain('data-testid="live-why"')
    expect(html).toContain(WHY.bicep_curl.slow_lower!.zh)
    expect(html).toContain(CUES.bicep_curl.slow_lower.live.zh)
  })

  it('有傷病（Profile）：細節寫「不舒服就停」；左右只在雙手一起做的動作量得到時寫，量不到寫側面量不到', () => {
    expect(renderWith(withReps([curlRep(0, 1.5)]), { profile: { level: 'beginner', injured: true } })).toContain('不舒服就停')
    expect(renderWith(withReps([curlRep(0, 1.5)]))).not.toContain('data-testid="live-rep-sym"')
    const press = (sym: Rep['sym']): Rep => ({ ...curlRep(0, 1.5), checks: [], sym })
    const even = renderWith(withReps([press({ diff: 4 })], 'shoulder_press'), { exercise: 'shoulder_press' })
    expect(even).toContain('data-testid="live-rep-sym"')
    expect(even).toContain('左右差 4°')
    expect(renderWith(withReps([press(null)], 'shoulder_press'), { exercise: 'shoulder_press' })).toContain('量不到（要正面拍）')
  })
})

/** 第 1 個 PR 第 2 輪審查：即時頁上「看這組的 AI 流程紀錄」也用新分頁開（和導覽列同一套），不然這組做到一半就丟了。 */
describe('細節裡的 AI 流程紀錄連結（ROY-796 審查）', () => {
  afterEach(() => setLivePageOpen(false))
  it('即時頁開著：新分頁開（target=_blank、rel=noopener）；不在即時頁（例：測試直接渲染面板）同分頁', () => {
    const href = '/agent-log/web-1b4e28ba-2fa1-41d2-883f-0016d3cca427'
    expect(renderWith(snap(24), { logHref: href })).not.toContain('target="_blank"')
    setLivePageOpen(true)
    const html = renderWith(snap(24), { logHref: href })
    expect(html).toMatch(/<a[^>]*data-testid="live-agent-log"[^>]*>/)
    const a = html.match(/<a[^>]*data-testid="live-agent-log"[^>]*>/)![0]
    expect(a).toContain('target="_blank"')
    expect(a).toContain('rel="noopener"')
  })
})
