import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DASH, formatValue } from './format'
import { containRect, firstRepStart, frameAt, jointVisible, nearestFrame, phaseAt, repAt } from './frames'
import { collectLayers, layers, type LayerDef } from './layers'
import { collectPanels, panels, type PanelDef } from './panels'
import { countingAngle } from './panels/angle_chart'
import { createPlayhead } from './playhead'
import { dropUnknownUnits, type Series } from './useAnalysisData'

const kp = (y: number, x: number, s = 0.9) => Array.from({ length: 17 }, () => [y, x, s] as [number, number, number])
const series = {
  duration_sec: 2,
  keypoint_names: [],
  angle_meta: [
    { key: 'a', label: 'A', unit: 'deg', marker: '①', anchor: 'right_elbow', side: 'right' },
    { key: 'b', label: 'B', unit: 'deg', marker: null, anchor: null, side: null },
  ],
  frames: [
    { t_sec: 0, kp: kp(0.2, 0.2), angles: { a: 100, b: 10 }, counter_value: 100 },
    { t_sec: 1, kp: kp(0.6, 0.4), angles: { a: 60, b: null }, counter_value: 60 },
    { t_sec: 2, kp: kp(0.2, 0.2), angles: { a: null, b: 12 }, counter_value: null },
  ],
  reps: [
    {
      rep: 1, side: 'right', counted: true, t_start: 0.2, t_end: 1.8,
      phases: [
        { name: 'ascent', t_start: 0.2, t_end: 0.8 },
        { name: 'top', t_start: 0.8, t_end: 1.0 },
        { name: 'descent', t_start: 1.0, t_end: 1.6 },
        { name: 'bottom', t_start: 1.6, t_end: 1.8 },
      ],
      key_times: { bottom: 0.2, mid: 0.5, top: 0.9 },
    },
  ],
} as unknown as Series

describe('formatValue：只顯示後端給的數字，沒量到不顯示 0', () => {
  it('null、undefined、NaN → —', () => {
    expect(formatValue(null, 'deg')).toBe(DASH)
    expect(formatValue(undefined, 'sec')).toBe(DASH)
    expect(formatValue(Number.NaN, 'pct')).toBe(DASH)
    expect(formatValue(0, 'deg')).toBe('0°')
  })
  it('不認得的單位（公分、公尺）→ —', () => {
    expect(formatValue(12, 'cm')).toBe(DASH)
    expect(formatValue(1.2, 'm')).toBe(DASH)
  })
  it('合約的單位照常排版', () => {
    expect(formatValue(151.7, 'deg')).toBe('151.7°')
    expect(formatValue(125, 'deg')).toBe('125°')
    expect(formatValue(1.42, 'sec')).toBe('1.42 s')
    expect(formatValue(88, 'pct_of_first_rep')).toBe('88% of rep 1')
    expect(formatValue(88, 'pct_of_first_rep', 'zh')).toBe('第 1 下的 88%')
  })
})

describe('frames：內插、最近一幀、第幾下、階段', () => {
  it('關鍵點兩筆之間線性內插', () => {
    const f = frameAt(series, 0.5)!
    expect(f.kp[0]![0]).toBeCloseTo(0.4)
    expect(f.kp[0]![1]).toBeCloseTo(0.3)
  })
  it('數值用最近的那一幀，不內插', () => {
    expect(nearestFrame(series, 0.4)!.angles.a).toBe(100)
    expect(nearestFrame(series, 0.6)!.angles.a).toBe(60)
  })
  it('repAt：最後一個已經開始的那一下；還沒開始是第一下', () => {
    const reps = [
      { rep: 1, t_start: 1, t_end: 2 },
      { rep: 2, t_start: 3, t_end: 4 },
    ]
    expect(repAt(reps, 0)?.rep).toBe(1)
    expect(repAt(reps, 2.5)?.rep).toBe(1)
    expect(repAt(reps, 3)?.rep).toBe(2)
  })
  it('phaseAt', () => {
    expect(phaseAt(series, 0.5)).toBe('ascent')
    expect(phaseAt(series, 0.9)).toBe('top')
    expect(phaseAt(series, 1.3)).toBe('descent')
    expect(phaseAt(series, 1.95)).toBe(null)
  })
  it('containRect 扣掉留白', () => {
    expect(containRect(400, 400, 3, 4)).toEqual({ x: 50, y: 0, w: 300, h: 400 })
  })
})

describe('角度曲線', () => {
  it('預設畫 counter_value 對得上的那個角度', () => {
    expect(countingAngle(series)).toBe('a')
  })
})

describe('單位守門：dropUnknownUnits', () => {
  it('拿掉單位不認得的指標並留警告，其他照留', () => {
    const raw = {
      metrics_meta: [
        { key: 'rom', unit: 'cm' },
        { key: 'tempo', unit: 'sec' },
      ],
      reps: [{ metrics: { rom: 30, tempo: 1.2 } }],
      set_metrics: { rom: 1 },
    }
    const { session, warnings } = dropUnknownUnits(raw)
    expect(warnings).toEqual([{ kind: 'unit', key: 'rom', label: expect.any(String), unit: 'cm' }])
    expect(session).toEqual({ metrics_meta: [{ key: 'tempo', unit: 'sec' }], reps: [{ metrics: { tempo: 1.2 } }], set_metrics: {} })
    expect(raw.metrics_meta).toHaveLength(2) // 不改原物件
  })
})

describe('外掛點：只加檔就多一塊', () => {
  it('面板照 order 排（ROY-782：分數＋總結 → 做得好／要改 → 每一下，其餘收在進階）；多一個檔就多一塊；id 重複直接丟錯', () => {
    // agent_log：完整流程紀錄的連結（ROY-792），一行小字，放在分數＋總結下面，不收在進階
    expect(panels.filter((p) => p.zone !== 'details').map((p) => p.id)).toEqual(['header', 'agent_log', 'points', 'rep_list'])
    // 進階：通過率 → AI 原句與查核 → 每下小卡 → 檢查清單 → 看不到的 → MCP → 角度與曲線 → 數字 → 模型與耗時
    expect(panels.filter((p) => p.zone === 'details').map((p) => p.id)).toEqual([
      'pass_rate',
      'coach',
      'rep_chips',
      'checklist',
      'not_visible',
      'mcp',
      'phase',
      'angle_chart',
      'rep_numbers',
      'frame_values',
      'models',
    ])
    const dummy: PanelDef = { id: 'zz', order: 1, Component: () => null }
    const more = collectPanels({ ...Object.fromEntries(panels.map((p) => [`./${p.id}.tsx`, p])), './zz.tsx': dummy })
    expect(more.map((p) => p.id)).toEqual(['zz', ...panels.map((p) => p.id)])
    expect(() => collectPanels({ './a.tsx': dummy, './b.tsx': dummy })).toThrow(/重複/)
  })
  it('圖層：skeleton、markers 預設開', () => {
    expect(layers.map((l) => [l.id, l.defaultOn])).toEqual([['skeleton', true], ['markers', true]])
    const bad = { id: 'x' } as unknown as LayerDef
    expect(() => collectLayers({ './x.ts': bad })).toThrow(/預設匯出/)
  })
})

describe('一打開停在第一個計入的下（片頭常是全黑的 logo）', () => {
  const reps = [
    { rep: 1, t_start: 1.2, t_end: 4, counted: false },
    { rep: 3, t_start: 7.24, t_end: 9.9, counted: true },
    { rep: 2, t_start: 4.27, t_end: 7, counted: true },
  ]
  beforeEach(() => {
    vi.stubGlobal('requestAnimationFrame', () => 1)
    vi.stubGlobal('cancelAnimationFrame', () => {})
  })
  afterEach(() => vi.unstubAllGlobals())
  const fakeVideo = (over: Record<string, unknown> = {}) =>
    Object.assign(new EventTarget(), {
      paused: true, ended: false, currentTime: 0, duration: 21, playbackRate: 1, readyState: 1, ...over,
    }) as unknown as HTMLVideoElement

  it('firstRepStart：最早開始的計入的那一下；都沒計入用最早的那一下；沒有下數是 0', () => {
    expect(firstRepStart(reps)).toBe(4.27)
    expect(firstRepStart(reps.map((r) => ({ ...r, counted: false })))).toBe(1.2)
    expect(firstRepStart([])).toBe(0)
  })
  it('播放頭從 start 開始，第幾下跟著它', () => {
    const store = createPlayhead({ duration: 21, reps, start: 4.27 })
    expect(store.getSnapshot()).toMatchObject({ t: 4.27, rep: 2 })
    store.dispose()
  })
  it('start 超過長度就停在最後', () => {
    const store = createPlayhead({ duration: 3, reps, start: 4.27 })
    expect(store.getSnapshot().t).toBe(3)
    store.dispose()
  })
  it('接上影片：影片跳到播放頭的位置（不是 0）；之後照樣能拉回 0', () => {
    const store = createPlayhead({ duration: 21, reps, start: 4.27 })
    const el = fakeVideo()
    store.attachVideo(el)
    expect(el.currentTime).toBe(4.27)
    expect(store.getSnapshot()).toMatchObject({ t: 4.27, rep: 2, duration: 21 })
    store.seek(0)
    expect(el.currentTime).toBe(0)
    expect(store.getSnapshot().t).toBe(0)
    store.dispose()
  })
  it('還沒有中繼資料時，影片的 0 不會蓋掉播放頭；中繼資料到了影片跳過來', () => {
    const store = createPlayhead({ duration: 21, reps, start: 4.27 })
    const el = fakeVideo({ readyState: 0 })
    store.attachVideo(el)
    el.dispatchEvent(new Event('timeupdate'))
    expect(store.getSnapshot().t).toBe(4.27)
    Object.assign(el, { readyState: 1 })
    el.dispatchEvent(new Event('loadedmetadata'))
    expect(el.currentTime).toBe(4.27)
    store.dispose()
  })
  it('同一個影片元素換來源（瀏覽器裡那份播不出來，改播網址那份）：接著原本的位置，不跳回 0', () => {
    const store = createPlayhead({ duration: 21, reps, start: 4.27 })
    const el = fakeVideo()
    store.attachVideo(el)
    store.seek(7.5)
    // 換 src 時瀏覽器把影片重設成 0、readyState 變 0，並發 emptied 和 timeupdate
    Object.assign(el, { readyState: 0, currentTime: 0 })
    el.dispatchEvent(new Event('emptied'))
    el.dispatchEvent(new Event('timeupdate'))
    expect(store.getSnapshot().t).toBe(7.5)
    Object.assign(el, { readyState: 1 })
    el.dispatchEvent(new Event('loadedmetadata'))
    expect(el.currentTime).toBe(7.5)
    expect(store.getSnapshot()).toMatchObject({ t: 7.5, rep: 3 })
    store.dispose()
  })
  it('影片已經在播（使用者先按了播放）就不硬拉', () => {
    const store = createPlayhead({ duration: 21, reps, start: 4.27 })
    const el = fakeVideo({ paused: false, currentTime: 0.5, requestVideoFrameCallback: () => 1, cancelVideoFrameCallback: () => {} })
    store.attachVideo(el)
    expect(el.currentTime).toBe(0.5)
    store.dispose()
  })
})

describe('自查修正', () => {
  it('整組都是 null 的角度不會被當成計次角度', () => {
    const s = {
      ...series,
      angle_meta: [{ key: 'z', label: 'Z', unit: 'deg', marker: null, anchor: null, side: null }, ...series.angle_meta],
      frames: series.frames.map((f) => ({ ...f, angles: { ...f.angles, z: null } })),
    } as unknown as Series
    expect(countingAngle(s)).toBe('a')
  })
  it('in_frame 是 false 的關節看不到；內插時兩幀都在才算在', () => {
    const all = Array.from({ length: 17 }, () => true)
    const out8 = all.map((_, i) => i !== 8)
    const s = { ...series, frames: series.frames.map((f, i) => ({ ...f, in_frame: i === 1 ? out8 : all })) } as unknown as Series
    expect(jointVisible(frameAt(s, 0)!, 8)).toBe(true)
    expect(jointVisible(frameAt(s, 0.5)!, 8)).toBe(false)
    expect(jointVisible(frameAt(s, 0.5)!, 7)).toBe(true)
    expect(jointVisible(frameAt(s, 1)!, 8)).toBe(false)
  })
  it('即時引擎：第 1 下的開始時間（取到毫秒）比第一個看得到人的幀早不到 1 毫秒，照樣畫得到（PM 第 3 輪第 3 項）', () => {
    // 重現資料 live-20261213T114147-132a：0.5001 那幀沒抓到人，第一個看得到的是 0.6014，第 1 下記 0.601
    const none = Array.from({ length: 17 }, () => [0, 0, 0] as [number, number, number])
    const off = Array.from({ length: 17 }, () => false)
    const on = Array.from({ length: 17 }, () => true)
    const s = {
      ...series,
      frames: [
        { t_sec: 0.5001, kp: none, angles: { a: null, b: null }, in_frame: off },
        { t_sec: 0.6014, kp: kp(0.3, 0.5, 0.99), angles: { a: 90, b: 5 }, in_frame: on },
        { t_sec: 0.7005, kp: kp(0.32, 0.5, 0.99), angles: { a: 80, b: 5 }, in_frame: on },
        { t_sec: 0.8007, kp: none, angles: { a: null, b: null }, in_frame: off },
      ],
    } as unknown as Series
    const start = frameAt(s, 0.601)!
    expect(jointVisible(start, 8)).toBe(true)
    expect(start.kp[8]).toEqual([0.3, 0.5, 0.99])
    expect(start.t_sec).toBe(0.601)
    // 反過來：最後一個看得到的幀（0.7005）記成 0.701，下一幀沒抓到人，也照樣畫得到
    expect(jointVisible(frameAt(s, 0.701)!, 8)).toBe(true)
    // 真的落在兩幀中間（不是捨入差）：照舊兩幀都看得到才算
    expect(jointVisible(frameAt(s, 0.55)!, 8)).toBe(false)
    expect(jointVisible(frameAt(s, 0.75)!, 8)).toBe(false)
    expect(jointVisible(frameAt(s, 0.65)!, 8)).toBe(true)
  })
  it('影片拔掉後不會卡在播放中，長度回到序列的長度，按播放就會走', () => {
    vi.stubGlobal('requestAnimationFrame', () => 1)
    vi.stubGlobal('cancelAnimationFrame', () => {})
    try {
      const store = createPlayhead({ duration: 2, reps: [] })
      const el = Object.assign(new EventTarget(), {
        paused: false, ended: false, currentTime: 5, duration: 13.5, playbackRate: 1, readyState: 1,
        requestVideoFrameCallback: () => 1, cancelVideoFrameCallback: () => {},
      }) as unknown as HTMLVideoElement
      store.attachVideo(el)
      expect(store.getSnapshot()).toMatchObject({ playing: true, duration: 13.5, t: 5 })
      store.attachVideo(null)
      expect(store.getSnapshot()).toMatchObject({ playing: false, duration: 2, t: 2 })
      store.play()
      expect(store.getSnapshot()).toMatchObject({ playing: true, t: 0 })
      store.dispose()
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
