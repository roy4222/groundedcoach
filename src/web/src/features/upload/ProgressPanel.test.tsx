import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import type { Job } from '@/lib/api/useJob'
import { ProgressPanel } from './ProgressPanel'

// vitest 跑在 Node、沒有 DOM：用伺服器渲染看畫面上的字。讀語言要 useSyncExternalStore，這裡換成固定中文（同 hud.test.tsx）。
vi.mock('@/lib/i18n', async (importOriginal) => {
  const i18n = await importOriginal<typeof import('@/lib/i18n')>()
  return { ...i18n, useLang: () => 'zh', useStrings: (s: Parameters<typeof i18n.pick>[0]) => i18n.pick(s, 'zh') }
})

/**
 * 後端真的會發的步驟：上傳＋每一站的 `name`／`display_name`（agents/stations/*.py）＋影像分析的子步驟（ctx.substep）。
 * 後端只給英文名（12/13 PM 驗收：進度列出 Upload、Check video、…、Ask decision model）。
 */
const stationPy = Object.values(
  import.meta.glob<string>('../../../../../src/groundedcoach/agents/stations/*.py', { eager: true, query: '?raw', import: 'default' }),
)
function backendStages(): { id: string; en: string }[] {
  const out = [{ id: 'upload', en: 'Upload' }]
  for (const src of stationPy) {
    const id = /^\s+name = "([a-z0-9_]+)"/m.exec(src)?.[1]
    const en = /^\s+display_name = "([^"]+)"/m.exec(src)?.[1]
    if (id && en) out.push({ id, en })
    for (const m of src.matchAll(/ctx\.substep\("([a-z0-9_]+)", "([^"]+)"\)/g)) out.push({ id: m[1]!, en: m[2]! })
  }
  return out
}

function job(stages: { id: string; en: string }[]): Job {
  return {
    job_id: 'job-1',
    state: 'running',
    created_at: '2026-12-13T08:59:41+08:00',
    total_ms: null,
    session_id: null,
    error: null,
    stages: stages.map((s, i) => ({
      id: s.id,
      name: { en: s.en },
      state: i === stages.length - 1 ? 'running' : 'done',
      started_at: '2026-12-13T08:59:41+08:00',
      ms: i === stages.length - 1 ? null : 100,
      progress: null,
      mcp_tool: null,
      tool_calls: [],
      error: null,
    })),
  } as Job
}

/** 每一步那一列的步驟名（<li data-stage> 裡第一個 min-w-0 的 span）。 */
function stepNames(html: string): Record<string, string> {
  return Object.fromEntries([...html.matchAll(/data-stage="([^"]+)"[^>]*>.*?<span class="min-w-0[^"]*">([^<]*)<\/span>/g)].map((m) => [m[1]!, m[2]!]))
}

describe('上傳進度：中文介面的步驟名（P0-4）', () => {
  const stages = backendStages()

  it('真的讀到後端的站（至少 14 站，含 Ask decision model、Check video）', () => {
    expect(stages.length).toBeGreaterThanOrEqual(14)
    expect(stages).toEqual(expect.arrayContaining([{ id: 'judge', en: 'Ask decision model' }, { id: 'ingest', en: 'Check video' }]))
  })

  it('後端只給英文名：每一步照步驟 id 顯示中文，沒有英文字母', () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <ProgressPanel phase="analyzing" upload={null} job={job(stages)} pollError={null} />
      </MemoryRouter>,
    )
    const names = stepNames(html)
    expect(Object.keys(names).sort()).toEqual([...new Set(stages.map((s) => s.id))].sort())
    for (const [id, name] of Object.entries(names)) {
      // 對照組的名字是「System 1」（實驗裡的模型名），其他不能有英文字母
      if (id === 'system1_compare') continue
      expect(name, id).not.toMatch(/[A-Za-z]/)
    }
    expect(names.judge).toBe('決策模型看關鍵幀')
    expect(names.ingest).toBe('檢查影片')
  })
})
