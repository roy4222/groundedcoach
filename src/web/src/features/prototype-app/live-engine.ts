/**
 * PROTOTYPE（丟棄用）：即時模式在瀏覽器裡跑的規則引擎。
 * 骨架點來自瀏覽器端 MediaPipe（pose.ts）；這裡負責選手臂/腿、算主角度、切次數、每下檢查、給即時提示。
 * 門檻抄後端 rules.json 的意思但簡化過，標「前端規則，未查核」；有查核的建議要等這組送後端分析。
 */
export type Pt = [number, number, number]
export type Frame = { t: number; p: Pt[] | null }
export type ExId = 'bicep_curl' | 'shoulder_press' | 'lateral_raise' | 'goblet_squat' | 'bent_over_row'
export type CheckStatus = 'ok' | 'fix' | 'unknown' | 'waiting'
export type Check = { id: string; label: string; value: string; rule: string; status: CheckStatus }

export type RepStats = { minA: number; maxA: number; conSec: number; eccSec: number; swing: number | null; leanRange: number | null; leanMax: number | null }
export type Rep = RepStats & { n: number; tStart: number; tTop: number; tEnd: number; score: number; checks: Check[] }

type Side = { sh: number; el: number; wr: number; hip: number; knee: number; ankle: number }
const LEFT: Side = { sh: 11, el: 13, wr: 15, hip: 23, knee: 25, ankle: 27 }
const RIGHT: Side = { sh: 12, el: 14, wr: 16, hip: 24, knee: 26, ankle: 28 }

type ExCfg = {
  zh: string
  en: string
  view: string
  /** 主角度：在哪三個點量 */
  joints: (s: Side) => [number, number, number]
  angleLabel: string
  /** down：做動作時角度變小（彎舉、划船、深蹲）；up：做動作時角度變大（推舉、側平舉） */
  dir: 'down' | 'up'
  /** 換算成「活動量」後的門檻：活動量 > rest 算回到起點，< active 算到位 */
  rest: number
  active: number
  /** 先下放再起身（深蹲）：前半段是離心 */
  eccFirst?: boolean
  phases: [string, string, string, string]
  checks: (r: RepStats) => Check[]
}

const C = (id: string, label: string, value: string, rule: string, ok: boolean | null): Check => ({
  id,
  label,
  value,
  rule,
  status: ok == null ? 'unknown' : ok ? 'ok' : 'fix',
})
const deg = (x: number | null) => (x == null ? '看不到' : `${Math.round(x)}°`)
const ecc = (r: RepStats, label = '慢慢放') => C('ecc', label, `${r.eccSec.toFixed(1)} s`, '≥ 0.8 秒', r.eccSec >= 0.8)

export const EXERCISES: Record<ExId, ExCfg> = {
  bicep_curl: {
    zh: '啞鈴彎舉',
    en: 'Biceps Curl',
    view: '側面或斜 45°',
    joints: (s) => [s.sh, s.el, s.wr],
    angleLabel: '手肘角度',
    dir: 'down',
    rest: 140,
    active: 75,
    phases: ['舉起', '頂點', '下放', '底部'],
    checks: (r) => [
      C('rom_top', '舉到頂', deg(r.minA), '手肘 < 60°', r.minA < 60),
      C('rom_bottom', '放到底', deg(r.maxA), '手肘 > 150°', r.maxA > 150),
      C('swing', '上臂不晃', deg(r.swing), '晃動 < 35°', r.swing == null ? null : r.swing < 35),
      C('lean', '身體不晃', deg(r.leanRange), '擺動 < 10°', r.leanRange == null ? null : r.leanRange < 10),
      ecc(r),
    ],
  },
  shoulder_press: {
    zh: '站姿啞鈴肩推',
    en: 'Shoulder Press',
    view: '正面或側面',
    joints: (s) => [s.sh, s.el, s.wr],
    angleLabel: '手肘角度',
    dir: 'up',
    rest: 80,
    active: 40,
    phases: ['推起', '頂點', '下放', '肩高'],
    checks: (r) => [
      C('lockout', '推到頂', deg(r.maxA), '手肘 > 125°', r.maxA > 125),
      C('depth', '放到肩高', deg(r.minA), '手肘 < 100°', r.minA < 100),
      C('lean', '不後仰', deg(r.leanRange), '擺動 < 21°', r.leanRange == null ? null : r.leanRange < 21),
      ecc(r),
    ],
  },
  lateral_raise: {
    zh: '啞鈴側平舉',
    en: 'Lateral Raise',
    view: '正面',
    joints: (s) => [s.hip, s.sh, s.el],
    angleLabel: '手臂外展',
    dir: 'up',
    rest: 140,
    active: 110,
    phases: ['舉起', '頂點', '下放', '底部'],
    checks: (r) => [
      C('height', '舉到肩高', deg(r.maxA), '外展 > 75°', r.maxA > 75),
      C('too_high', '不舉過高', deg(r.maxA), '外展 < 110°', r.maxA < 110),
      C('lean', '身體不借力', deg(r.leanRange), '擺動 < 10°', r.leanRange == null ? null : r.leanRange < 10),
      ecc(r),
    ],
  },
  goblet_squat: {
    zh: '高腳杯深蹲',
    en: 'Goblet Squat',
    view: '側面或斜 45°',
    joints: (s) => [s.hip, s.knee, s.ankle],
    angleLabel: '膝蓋角度',
    dir: 'down',
    rest: 150,
    active: 115,
    eccFirst: true,
    phases: ['下蹲', '最低點', '起身', '站直'],
    checks: (r) => [
      C('depth', '蹲夠深', deg(r.minA), '膝 < 100°', r.minA < 100),
      C('trunk', '上身不前傾', deg(r.leanMax), '傾角 < 45°', r.leanMax == null ? null : r.leanMax < 45),
      C('ecc', '慢慢蹲', `${r.conSec.toFixed(1)} s`, '≥ 0.8 秒', r.conSec >= 0.8),
    ],
  },
  bent_over_row: {
    zh: '啞鈴划船',
    en: 'Dumbbell Row',
    view: '側面',
    joints: (s) => [s.sh, s.el, s.wr],
    angleLabel: '手肘角度',
    dir: 'down',
    rest: 140,
    active: 105,
    phases: ['拉起', '頂點', '放下', '底部'],
    checks: (r) => [
      C('pull', '拉到位', deg(r.minA), '手肘 < 100°', r.minA < 100),
      C('stable', '上身穩定', deg(r.leanRange), '擺動 < 20°', r.leanRange == null ? null : r.leanRange < 20),
      ecc(r),
    ],
  },
}
export const EX_IDS = Object.keys(EXERCISES) as ExId[]

/** 點在畫面裡、模型也有把握 */
export const seen = (q: Pt | undefined, v = 0.5) => !!q && q[2] > v && q[0] > -0.02 && q[0] < 1.02 && q[1] > -0.02 && q[1] < 1.02
const toDeg = (r: number) => (r * 180) / Math.PI
function angle(a: Pt, b: Pt, c: Pt, w: number, h: number) {
  const v1 = [(a[0] - b[0]) * w, (a[1] - b[1]) * h]
  const v2 = [(c[0] - b[0]) * w, (c[1] - b[1]) * h]
  const n = Math.hypot(v1[0], v1[1]) * Math.hypot(v2[0], v2[1])
  return n ? toDeg(Math.acos(Math.max(-1, Math.min(1, (v1[0] * v2[0] + v1[1] * v2[1]) / n)))) : null
}
const fromVertical = (top: Pt, bottom: Pt, w: number, h: number) => toDeg(Math.atan2((bottom[0] - top[0]) * w, (bottom[1] - top[1]) * h))

export type Analysis = {
  ex: ExId
  side: Side
  w: number
  h: number
  frames: Frame[]
  angle: (number | null)[]
  swing: (number | null)[]
  lean: (number | null)[]
  speed: (number | null)[]
  reps: Rep[]
}

/** 整段重算（即時模式每 0.15 秒重算一次；資料量小，夠快） */
export function analyze(ex: ExId, frames: Frame[], w: number, h: number): Analysis {
  const cfg = EXERCISES[ex]
  const vis = (s: Side) => {
    const [a, b, c] = cfg.joints(s)
    return frames.reduce((acc, f) => acc + (f.p ? Math.min(f.p[a][2], f.p[b][2], f.p[c][2]) : 0), 0)
  }
  const side = vis(LEFT) >= vis(RIGHT) ? LEFT : RIGHT
  const [ja, jb, jc] = cfg.joints(side)
  const rawA: (number | null)[] = []
  const rawS: (number | null)[] = []
  const rawL: (number | null)[] = []
  for (const f of frames) {
    const p = f.p
    if (!p || !seen(p[ja], 0.3) || !seen(p[jb], 0.3) || !seen(p[jc], 0.3)) {
      rawA.push(null)
      rawS.push(null)
      rawL.push(null)
      continue
    }
    rawA.push(angle(p[ja], p[jb], p[jc], w, h))
    const torso = seen(p[side.hip]) ? fromVertical(p[side.sh], p[side.hip], w, h) : null
    const upper = fromVertical(p[side.sh], p[side.el], w, h)
    rawS.push(torso == null ? Math.abs(upper) : Math.abs(upper - torso))
    const both = seen(p[11]) && seen(p[12]) && seen(p[23]) && seen(p[24])
    rawL.push(
      both
        ? fromVertical([(p[11][0] + p[12][0]) / 2, (p[11][1] + p[12][1]) / 2, 1], [(p[23][0] + p[24][0]) / 2, (p[23][1] + p[24][1]) / 2, 1], w, h)
        : null,
    )
  }
  const sm = (xs: (number | null)[], k = 2) =>
    xs.map((_, i) => {
      let s = 0
      let c = 0
      for (let j = i - k; j <= i + k; j++) if (xs[j] != null) (s += xs[j]!), c++
      return c ? s / c : null
    })
  const ang = sm(rawA)
  const swing = sm(rawS)
  const lean = sm(rawL)
  const speed = ang.map((a, i) => {
    const b = ang[i - 2]
    const dt = frames[i] && frames[i - 2] ? frames[i].t - frames[i - 2].t : 0
    return a == null || b == null || !dt ? null : (b - a) / dt
  })

  // 活動量：down 型直接用角度；up 型用 180−角度。活動量 > rest＝回到起點；< active＝到位
  const act = (a: number) => (cfg.dir === 'down' ? a : 180 - a)
  const reps: Rep[] = []
  // rest：在起點；active：做到位了；settling：剛回到起點，等角度不再往回（真的放到底）才結算這一下
  let state: 'unknown' | 'rest' | 'active' | 'settling' = 'unknown'
  let iStart = 0
  let tStart = 0
  let tTop = 0
  let best = 999
  let peak = -1
  let iPeak = 0
  const finalize = (iEnd: number) => {
    const seg = (xs: (number | null)[]) => xs.slice(iStart, iEnd + 1).filter((x): x is number => x != null)
    const as = seg(ang)
    const sw = seg(swing)
    const ln = seg(lean)
    const swingMax = sw.length ? Math.max(...sw.map((x) => Math.abs(x - sw[0]))) : null
    const tEnd = frames[iEnd].t
    const stats: RepStats = {
      minA: Math.min(...as),
      maxA: Math.max(...as),
      conSec: Math.max(0, tTop - tStart),
      eccSec: Math.max(0, tEnd - tTop),
      swing: swingMax != null && swingMax < 80 ? swingMax : null,
      leanRange: ln.length > 3 ? Math.max(...ln) - Math.min(...ln) : null,
      leanMax: ln.length > 3 ? Math.max(...ln.map(Math.abs)) : null,
    }
    const checks = cfg.checks(stats)
    const fixes = checks.filter((c) => c.status === 'fix').length
    reps.push({ ...stats, n: reps.length + 1, tStart, tTop, tEnd, checks, score: Math.max(40, 100 - fixes * 15) })
    // 下一下從這個最低活動點（放到底）開始算
    iStart = iEnd
    tStart = tEnd
  }
  ang.forEach((a, i) => {
    if (a == null) return
    const v = act(a)
    const t = frames[i].t
    if (state === 'unknown') {
      if (v > cfg.rest) state = 'rest'
      return
    }
    if (state === 'rest') {
      // 在起點時，起點跟著最「放開」的那一刻走
      if (v > cfg.rest && (peak < 0 || v >= peak)) {
        peak = v
        iStart = i
        tStart = t
      }
      if (v < cfg.active) {
        state = 'active'
        best = v
        tTop = t
        peak = -1
      }
      return
    }
    if (state === 'active') {
      if (v < best) {
        best = v
        tTop = t
      }
      if (v > cfg.rest) {
        state = 'settling'
        peak = v
        iPeak = i
      }
      return
    }
    // settling
    if (v > peak) {
      peak = v
      iPeak = i
    }
    if (v < peak - 8 || t - frames[iPeak].t > 0.5 || v < cfg.active) {
      finalize(iPeak)
      state = v < cfg.active ? 'active' : 'rest'
      best = v
      tTop = t
      peak = state === 'rest' ? v : -1
    }
  })
  return { ex, side, w, h, frames, angle: ang, swing, lean, speed, reps }
}

const CUE: Record<string, string> = {
  rom_top: '再往上帶一點，舉到肩膀前面。',
  rom_bottom: '手臂放直再舉下一下。',
  swing: '手肘貼住身體，只動前臂。',
  lean: '身體不要晃，重量可以先減一點。',
  ecc: '放下時數兩拍，慢慢來。',
  lockout: '推到手臂接近打直。',
  depth: '下放到肩膀高度再推。',
  height: '舉到和肩膀差不多高。',
  too_high: '舉到肩高就好，不用再往上。',
  trunk: '胸口挺起來，上身不要往前倒。',
  pull: '手肘再往後拉一點。',
  stable: '上身固定住，不要用身體甩。',
}

export type Advice = { rep: number; tone: 'ok' | 'fix'; text: string; basis: string }
export function adviceFor(r: Rep): Advice {
  const fix = r.checks.find((c) => c.status === 'fix')
  if (!fix) return { rep: r.n, tone: 'ok', text: '動作標準，保持這個節奏。', basis: `${r.checks.length} 項檢查全過` }
  return { rep: r.n, tone: 'fix', text: `${fix.label}沒過（${fix.value}）。${CUE[fix.id] ?? ''}`, basis: `前端規則：${fix.rule}` }
}

export type LiveView = {
  frame: Frame | null
  angle: number | null
  swing: number | null
  lean: number | null
  speed: number | null
  phase: string
  done: Rep[]
  current: { n: number; checks: Check[] } | null
  setScore: number | null
  advice: Advice[]
}

/** 最新一刻（即時）或某個時間點的狀態 */
export function viewAt(an: Analysis, t: number): LiveView {
  const cfg = EXERCISES[an.ex]
  let i = an.frames.length - 1
  while (i > 0 && an.frames[i].t > t) i--
  const a = an.angle[i] ?? null
  const prev = an.angle[Math.max(0, i - 3)]
  const v = a == null ? null : cfg.dir === 'down' ? a : 180 - a
  const pv = prev == null ? null : cfg.dir === 'down' ? prev : 180 - prev
  let phase = '—'
  if (v != null) {
    if (v < cfg.active) phase = cfg.phases[1]
    else if (v > cfg.rest) phase = cfg.phases[3]
    else if (pv != null) phase = v < pv ? cfg.phases[0] : cfg.phases[2]
  }
  const done = an.reps.filter((r) => r.tEnd <= t)
  const last = done[done.length - 1]
  const inRep = v != null && v <= cfg.rest && phase !== cfg.phases[3]
  const current = inRep ? { n: done.length + 1, checks: cfg.checks({ minA: 0, maxA: 0, conSec: 0, eccSec: 0, swing: null, leanRange: null, leanMax: null }).map((c) => ({ ...c, status: 'waiting' as const, value: '…' })) } : null
  return {
    frame: an.frames[i] ?? null,
    angle: a,
    swing: an.swing[i] ?? null,
    lean: an.lean[i] ?? null,
    speed: an.speed[i] ?? null,
    phase,
    done,
    current: current ?? (last ? { n: last.n, checks: last.checks } : null),
    setScore: done.length ? Math.round(done.reduce((s, r) => s + r.score, 0) / done.length) : null,
    advice: done.map(adviceFor).reverse(),
  }
}
