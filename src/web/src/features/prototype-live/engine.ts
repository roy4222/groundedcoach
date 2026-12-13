/**
 * PROTOTYPE（丟棄用）：即時訓練畫面的模擬引擎。
 * 骨架點是 MediaPipe 事先對影片算好的真資料（public/prototype-media/*.json）；
 * 次數、評分、AI 建議是前端用簡單規則模擬的，不是後端結果。
 */
import { useEffect, useMemo, useRef, useState } from 'react'

export type Pt = [number, number, number]
export type Frame = { t: number; p: Pt[] | null }
export type Pose = { w: number; h: number; fps: number; frames: Frame[] }

export type SourceId = 'classmate' | 'side' | 'camera'
export const SOURCES: { id: SourceId; label: string; hint: string }[] = [
  { id: 'classmate', label: '同學近拍', hint: '直式 1080×1920，近拍，常常抓不到全身' },
  { id: 'side', label: '側面範例', hint: 'CC BY 範例片（Kimmerle），側面全身' },
  { id: 'camera', label: '我的鏡頭', hint: '開電腦鏡頭；骨架與評分仍是模擬（要接後端即時模式）' },
]

/** MediaPipe 33 點裡畫骨架用的連線 */
export const BONES: [number, number][] = [
  [11, 12], [11, 13], [13, 15], [12, 14], [14, 16], [11, 23], [12, 24], [23, 24], [23, 25], [25, 27], [24, 26], [26, 28],
]

/** 編號標記：跟右邊「即時」數值的編號對應（像參考圖的 ①②③④） */
export type Marker = { n: number; joint: 'elbow' | 'shoulder' | 'hip' | 'wrist'; color: string; label: string }
export const MARKERS: Marker[] = [
  { n: 1, joint: 'elbow', color: '#facc15', label: '手肘角度' },
  { n: 2, joint: 'shoulder', color: '#a3e635', label: '上臂晃動' },
  { n: 3, joint: 'hip', color: '#4ade80', label: '軀幹前後傾' },
  { n: 4, joint: 'wrist', color: '#c084fc', label: '前臂速度' },
]

export type CheckStatus = 'ok' | 'fix' | 'unknown' | 'waiting'
export type Check = { id: string; label: string; value: string; rule: string; status: CheckStatus }
export type Rep = {
  n: number
  tStart: number
  tTop: number
  tEnd: number
  minAngle: number
  maxAngle: number
  conSec: number
  eccSec: number
  swing: number | null
  lean: number | null
  score: number
  checks: Check[]
}
export type Advice = { t: number; rep: number; tone: 'ok' | 'fix'; text: string; basis: string }

export type Live = {
  t: number
  frame: Frame | null
  elbow: number | null
  swing: number | null
  lean: number | null
  wrist: number | null
  phase: '舉起' | '頂點' | '下放' | '底部' | '—'
  repIndex: number // 目前落在第幾下（0 起算；-1＝還沒開始）
  done: Rep[] // 已完成的
  current: Rep | null // 正在做的這一下（用全片結果，但檢查項還沒到的標 waiting）
  setScore: number | null
  advice: Advice[]
}

const deg = (r: number) => (r * 180) / Math.PI
function angle(a: Pt, b: Pt, c: Pt, w: number, h: number) {
  const v1 = [(a[0] - b[0]) * w, (a[1] - b[1]) * h]
  const v2 = [(c[0] - b[0]) * w, (c[1] - b[1]) * h]
  const n = Math.hypot(v1[0], v1[1]) * Math.hypot(v2[0], v2[1])
  if (!n) return null
  return deg(Math.acos(Math.max(-1, Math.min(1, (v1[0] * v2[0] + v1[1] * v2[1]) / n))))
}
/** 向量和「往下的垂直線」的夾角 */
function fromVertical(top: Pt, bottom: Pt, w: number, h: number) {
  const dx = (bottom[0] - top[0]) * w
  const dy = (bottom[1] - top[1]) * h
  return deg(Math.atan2(dx, dy))
}
/** 點在畫面裡、而且模型有把握 */
export const seen = (q: Pt, v = 0.5) => q[2] > v && q[0] > -0.02 && q[0] < 1.02 && q[1] > -0.02 && q[1] < 1.02
const mid = (a: Pt, b: Pt): Pt => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, Math.min(a[2], b[2])]

type Side = { sh: number; el: number; wr: number; hip: number }
const LEFT: Side = { sh: 11, el: 13, wr: 15, hip: 23 }
const RIGHT: Side = { sh: 12, el: 14, wr: 16, hip: 24 }

export type Analysis = {
  pose: Pose
  side: Side
  elbow: (number | null)[]
  swing: (number | null)[]
  lean: (number | null)[]
  wrist: (number | null)[]
  reps: Rep[]
  duration: number
}

function smooth(xs: (number | null)[], k = 2) {
  return xs.map((_, i) => {
    let s = 0
    let c = 0
    for (let j = i - k; j <= i + k; j++) {
      const v = xs[j]
      if (v != null) {
        s += v
        c++
      }
    }
    return c ? s / c : null
  })
}

/** 一次算完整支片：選比較看得清楚的那隻手、平滑角度、切出每一下、每下評分。 */
export function analyze(pose: Pose): Analysis {
  const { w, h, frames } = pose
  const vis = (s: Side) => frames.reduce((a, f) => a + (f.p ? Math.min(f.p[s.sh][2], f.p[s.el][2], f.p[s.wr][2]) : 0), 0)
  const side = vis(LEFT) >= vis(RIGHT) ? LEFT : RIGHT
  const raw = frames.map((f) => {
    const p = f.p
    if (!p || Math.min(p[side.sh][2], p[side.el][2], p[side.wr][2]) < 0.3) return { e: null, s: null, l: null, w: null }
    const e = angle(p[side.sh], p[side.el], p[side.wr], w, h)
    const torso = seen(p[side.hip]) ? fromVertical(p[side.sh], p[side.hip], w, h) : null
    const upper = fromVertical(p[side.sh], p[side.el], w, h)
    const s = torso == null ? Math.abs(upper) : Math.abs(upper - torso)
    const sh = mid(p[11], p[12])
    const hp = mid(p[23], p[24])
    const l = seen(p[23]) && seen(p[24]) && seen(p[11]) && seen(p[12]) ? fromVertical(sh, hp, w, h) : null
    return { e, s, l, w: null as number | null }
  })
  const elbow = smooth(raw.map((r) => r.e))
  const swing = smooth(raw.map((r) => r.s))
  const lean = smooth(raw.map((r) => r.l))
  // 前臂速度：手肘角度每秒變多少（°/s），正＝舉起
  const wrist = elbow.map((a, i) => {
    const b = elbow[i - 2]
    return a == null || b == null ? null : ((b - a) * pose.fps) / 2
  })

  // 切次數：角度從 >140（放下）掉到 <75（舉起）再回到 >140 算一下
  const DOWN = 140
  const UP = 75
  const reps: Rep[] = []
  let state: 'down' | 'up' | 'unknown' = 'unknown'
  let tStart = 0
  let tTop = 0
  let minA = 999
  let maxA = 0
  let iStart = 0
  elbow.forEach((a, i) => {
    if (a == null) return
    const t = frames[i].t
    if (state === 'unknown') {
      if (a > DOWN) state = 'down'
      return
    }
    if (state === 'down') {
      if (a > DOWN) {
        tStart = t
        iStart = i
        maxA = Math.max(a, 0)
      }
      if (a < UP) {
        state = 'up'
        minA = a
        tTop = t
      }
      return
    }
    // up
    if (a < minA) {
      minA = a
      tTop = t
    }
    if (a > DOWN) {
      const seg = (xs: (number | null)[]) => xs.slice(iStart, i + 1).filter((x): x is number => x != null)
      const sw = seg(swing)
      const ln = seg(lean)
      const sw0 = sw[0] ?? 0
      const swingMax = sw.length ? Math.max(...sw.map((x) => Math.abs(x - sw0))) : null
      // 近拍片骨架亂跳時會算出 100° 以上的晃動，不合理，當成看不到
      const swingOk = swingMax != null && swingMax < 80 ? swingMax : null
      const leanRange = ln.length > 3 ? Math.max(...ln) - Math.min(...ln) : null
      reps.push(scoreRep(reps.length + 1, tStart, tTop, t, minA, Math.max(maxA, a), swingOk, leanRange))
      state = 'down'
      tStart = t
      iStart = i
      maxA = a
    }
  })
  const duration = frames.length ? frames[frames.length - 1].t : 0
  return { pose, side, elbow, swing, lean, wrist, reps, duration }
}

function scoreRep(n: number, tStart: number, tTop: number, tEnd: number, minA: number, maxA: number, swing: number | null, lean: number | null): Rep {
  const conSec = Math.max(0, tTop - tStart)
  const eccSec = Math.max(0, tEnd - tTop)
  const checks: Check[] = [
    { id: 'rom_top', label: '舉到頂', value: `${Math.round(minA)}°`, rule: '手肘 < 60°', status: minA < 60 ? 'ok' : 'fix' },
    { id: 'rom_bottom', label: '放到底', value: `${Math.round(maxA)}°`, rule: '手肘 > 150°', status: maxA > 150 ? 'ok' : 'fix' },
    {
      id: 'swing',
      label: '上臂不晃',
      value: swing == null ? '—' : `${Math.round(swing)}°`,
      rule: '上臂晃動 < 35°',
      status: swing == null ? 'unknown' : swing < 35 ? 'ok' : 'fix',
    },
    {
      id: 'lean',
      label: '身體不晃',
      value: lean == null ? '看不到' : `${Math.round(lean)}°`,
      rule: '軀幹擺動 < 10°',
      status: lean == null ? 'unknown' : lean < 10 ? 'ok' : 'fix',
    },
    { id: 'ecc', label: '慢慢放', value: `${eccSec.toFixed(1)} s`, rule: '下放 ≥ 0.8 秒', status: eccSec >= 0.8 ? 'ok' : 'fix' },
  ]
  const fixes = checks.filter((c) => c.status === 'fix').length
  const score = Math.max(40, 100 - fixes * 12 - (swing != null ? Math.max(0, Math.round((swing - 20) / 3)) : 4))
  return { n, tStart, tTop, tEnd, minAngle: minA, maxAngle: maxA, conSec, eccSec, swing, lean, score, checks }
}

const ADVICE: Record<string, (r: Rep) => { text: string; basis: string }> = {
  swing: (r) => ({ text: `上臂往前晃了 ${Math.round(r.swing ?? 0)}°。下一下手肘貼住身體，只動前臂。`, basis: '規則：上臂晃動 < 35° · 出處 ACE' }),
  ecc: (r) => ({ text: `下放只花 ${r.eccSec.toFixed(1)} 秒，太快了。放下時數兩拍。`, basis: '規則：下放 ≥ 0.8 秒 · 出處 NSCA' }),
  rom_top: (r) => ({ text: `只舉到 ${Math.round(r.minAngle)}°，再往上帶一點，舉到肩膀前面。`, basis: '規則：手肘 < 60° · 出處 ACE' }),
  rom_bottom: (r) => ({ text: `只放到 ${Math.round(r.maxAngle)}°，手臂要放直再舉下一下。`, basis: '規則：手肘 > 150° · 出處 ACE' }),
  lean: (r) => ({ text: `身體前後擺了 ${Math.round(r.lean ?? 0)}°，在借力。重量可以先減一點。`, basis: '規則：軀幹擺動 < 10° · 出處 ACSM' }),
}

export function adviceFor(r: Rep): Advice {
  const fix = r.checks.find((c) => c.status === 'fix')
  if (!fix) return { t: r.tEnd, rep: r.n, tone: 'ok', text: '動作標準，保持這個節奏。', basis: `5 項檢查全過 · 分數 ${r.score}` }
  const a = ADVICE[fix.id](r)
  return { t: r.tEnd, rep: r.n, tone: 'fix', ...a }
}

/** 某個時間點的即時狀態 */
export function liveAt(an: Analysis, t: number): Live {
  const { pose } = an
  const i = Math.max(0, Math.min(pose.frames.length - 1, Math.round(t * pose.fps)))
  const frame = pose.frames[i] ?? null
  const e = an.elbow[i]
  const prev = an.elbow[Math.max(0, i - 2)]
  let phase: Live['phase'] = '—'
  if (e != null) {
    if (e < 70) phase = '頂點'
    else if (e > 145) phase = '底部'
    else if (prev != null) phase = e < prev ? '舉起' : '下放'
  }
  const done = an.reps.filter((r) => r.tEnd <= t)
  const cur = an.reps.find((r) => r.tStart <= t && t < r.tEnd) ?? null
  const current = cur
    ? {
        ...cur,
        checks: cur.checks.map((c) => {
          // 這一下還沒做完：要到頂才知道的、要放完才知道的，先標 waiting
          if ((c.id === 'rom_top' || c.id === 'swing') && t < cur.tTop) return { ...c, status: 'waiting' as const, value: '…' }
          if (c.id === 'ecc' || c.id === 'rom_bottom' || c.id === 'lean') return { ...c, status: 'waiting' as const, value: '…' }
          return c
        }),
      }
    : null
  const setScore = done.length ? Math.round(done.reduce((a, r) => a + r.score, 0) / done.length) : null
  return {
    t,
    frame,
    elbow: e,
    swing: an.swing[i],
    lean: an.lean[i],
    wrist: an.wrist[i],
    phase,
    repIndex: cur ? cur.n - 1 : done.length - 1,
    done,
    current,
    setScore,
    advice: done.map(adviceFor).reverse(),
  }
}

/** 讀骨架點＋分析（換來源時重讀） */
export function useAnalysis(source: SourceId) {
  const file = source === 'camera' ? 'side' : source
  const [an, setAn] = useState<Analysis | null>(null)
  useEffect(() => {
    let alive = true
    setAn(null)
    fetch(`/prototype-media/${file}.json`)
      .then((r) => r.json())
      .then((pose: Pose) => alive && setAn(analyze(pose)))
    return () => {
      alive = false
    }
  }, [file])
  return an
}

/** 影片元素＋播放時間（鏡頭模式用內部時鐘跑範例資料） */
export function usePlayer(source: SourceId, mountKey = '') {
  const ref = useRef<HTMLVideoElement | null>(null)
  const [t, setT] = useState(0)
  const lastT = useRef(0)
  lastT.current = t
  const [playing, setPlaying] = useState(true)
  const [camError, setCamError] = useState<string | null>(null)
  useEffect(() => {
    const v = ref.current
    if (!v) return
    let stream: MediaStream | null = null
    setCamError(null)
    if (source === 'camera') {
      v.removeAttribute('src')
      navigator.mediaDevices
        ?.getUserMedia({ video: { width: 1280, height: 720 }, audio: false })
        .then((s) => {
          stream = s
          v.srcObject = s
          void v.play()
        })
        .catch((e: Error) => setCamError(e.message))
    } else {
      v.srcObject = null
      const keep = v.hasAttribute('data-src') ? 0 : lastT.current
      v.setAttribute('data-src', source)
      v.src = `/prototype-media/${source}.mp4`
      v.loop = true
      v.muted = true
      // 換版本時從剛剛的時間接著播
      v.onloadedmetadata = () => {
        if (keep && keep < v.duration) v.currentTime = keep
      }
      void v.play().then(() => setPlaying(true)).catch(() => setPlaying(false))
    }
    return () => stream?.getTracks().forEach((tr) => tr.stop())
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source, mountKey])
  useEffect(() => {
    let raf = 0
    const start = performance.now()
    const tick = () => {
      const v = ref.current
      if (source === 'camera') setT(((performance.now() - start) / 1000) % 34)
      else if (v) setT(v.currentTime)
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [source, mountKey])
  const toggle = () => {
    const v = ref.current
    if (!v || source === 'camera') return
    if (v.paused) {
      void v.play()
      setPlaying(true)
    } else {
      v.pause()
      setPlaying(false)
    }
  }
  const seek = (s: number) => {
    const v = ref.current
    if (v && source !== 'camera') v.currentTime = s
  }
  return { ref, t, playing, toggle, seek, camError }
}

export function useLive(an: Analysis | null, t: number) {
  return useMemo(() => (an ? liveAt(an, t) : null), [an, t])
}

/** 右邊「即時」四個數值的文字（編號對應骨架上的 ①②③④） */
export function liveText(live: Live | null, n: number) {
  if (!live) return '—'
  if (n === 1) return fmt(live.elbow, '°')
  if (n === 2) return fmt(live.swing, '°')
  if (n === 3) return live.lean == null ? '看不到' : fmt(live.lean, '°')
  return live.wrist == null ? '—' : `${live.wrist > 0 ? '+' : ''}${Math.round(live.wrist)}°/s`
}

export const fmt = (x: number | null | undefined, unit = '', digits = 0) => (x == null ? '—' : `${x.toFixed(digits)}${unit}`)
