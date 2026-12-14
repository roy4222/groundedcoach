/// <reference types="node" />
// 這支測試要讀夾具 JSON，需要 Node 的型別。
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { analyze, isMidCheck, PEAK_RISE } from './engine'
import { EXERCISES, EXERCISE_IDS, type Joint } from './exercises'
import strings from './strings'
import type { CheckId, ExerciseId, Landmark, PoseFrame, Rep, Side } from './types'

const outcomes = (rep: Rep) => Object.fromEntries(rep.checks.map((c) => [c.id, c.outcome]))
const check = (rep: Rep, id: CheckId) => rep.checks.find((c) => c.id === id)

describe('側面片夾具（Kimmerle CC BY，MediaPipe full，約 12 fps）', () => {
  const clip = JSON.parse(
    readFileSync(new URL('./fixtures/bicep_curl_side_kimmerle.json', import.meta.url), 'utf8'),
  ) as { w: number; h: number; fps: number; frames: PoseFrame[] }
  const result = analyze('bicep_curl', clip.frames, clip.w, clip.h)

  it('彎舉計入 10 下，用看得比較清楚的右手', () => {
    expect(result.reps).toHaveLength(10)
    expect(result.side).toBe('right')
    for (let i = 1; i < result.reps.length; i++) expect(result.reps[i].start).toBeGreaterThanOrEqual(result.reps[i - 1].end)
  })

  it('等真的放到底才結算：每一下「放到底」都通過', () => {
    expect(result.reps.map((r) => check(r, 'reach_bottom')?.outcome)).toEqual(Array(10).fill('ok'))
  })

  // ROY-764：第 10 下在 34.12 秒放到底，片尾卡（找不到人）從 34.95 秒開始；平常要等放到底後 0.5 秒才結算，
  // 片尾只要再早一點（或尾端掉幾幀），第 10 下就還在等、播完就被丟掉。
  const endsAt = (sec: number) => clip.frames.map((f) => (f.t > sec ? { t: f.t, p: null } : f))

  it('片子在最後一下剛放到底時就結束：還在播時不提早結算；播完收尾（final）照樣計入，結束點是最放開那一刻', () => {
    const cut = endsAt(34.5)
    expect(analyze('bicep_curl', cut, clip.w, clip.h).reps).toHaveLength(9)
    const done = analyze('bicep_curl', cut, clip.w, clip.h, { final: true })
    expect(done.reps).toHaveLength(10)
    expect(done.reps[9].end).toBeCloseTo(34.117, 2)
    expect(check(done.reps[9], 'reach_bottom')?.outcome).toBe('ok')
  })

  /**
   * ROY-796 B：3/4 側面量的手肘角度在舉的途中會晃（第 1 下 1.08 秒先掉到約 64° 又回到 80° 多）。只看「從極值往回 8°」
   * 會在晃的那一下就送 peak，bottom 那張不是到位。要極值先過「舉到頂」的門檻（< 60°）才算到位。
   * （第 1 下 1.9 秒到 46°、回到 86° 再到 2.92 秒的 44°：46° 那刻已經到位，在那之後送也對，bottom 那張是到位的樣子。）
   */
  it('過了到位（送 peak）：舉的途中晃一下不算；每一下送的 bottom 都是到位（< 60°），在那之後、放到底之前才送', () => {
    const first = new Map<number, { t: number; top: number }>()
    for (let i = 1; i <= clip.frames.length && first.size < 10; i++) {
      const a = analyze('bicep_curl', clip.frames.slice(0, i), clip.w, clip.h)
      const n = a.reps.length + 1
      if (a.pending?.pastTop && a.pending.top !== null && !first.has(n)) first.set(n, { t: clip.frames[i - 1].t, top: a.pending.top })
    }
    expect([...first.keys()]).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
    const angleAt = (t: number) => result.angle[clip.frames.findIndex((f) => f.t === t)]!
    result.reps.forEach((rep, k) => {
      const hit = first.get(k + 1)!
      expect(angleAt(hit.top), `第 ${k + 1} 下送的 bottom（${hit.top} 秒）是到位`).toBeLessThan(60)
      expect(hit.top, `第 ${k + 1} 下`).toBeGreaterThanOrEqual(rep.start)
      expect(hit.t, `第 ${k + 1} 下在到位之後`).toBeGreaterThan(hit.top)
      expect(hit.t, `第 ${k + 1} 下在放到底之前`).toBeLessThan(rep.end)
      if (k > 0) expect(hit.top, `第 ${k + 1} 下只有一個谷：就是這一下的到位`).toBeCloseTo(rep.top, 5)
    })
  })

  it('播完收尾不多算：還沒放回起點的那一下不算；已經結算過的不重複', () => {
    expect(analyze('bicep_curl', endsAt(33.2), clip.w, clip.h, { final: true }).reps).toHaveLength(9)
    expect(analyze('bicep_curl', clip.frames, clip.w, clip.h, { final: true }).reps).toHaveLength(10)
  })
})

// ---- 合成序列：用幾何算出 33 點，讓主角度照設計的曲線走 ----

const W = 1280
const H = 720
const FPS = 30
type Pt = [number, number]
/** 主角度、軀幹傾角、上臂和軀幹的夾角（°） */
type Pose = { angle: number; lean: number; arm: number }
/** 花 sec 秒線性走到這個姿勢 */
type Key = Pose & { sec: number }

const IDX: Record<Joint, [left: number, right: number]> = {
  shoulder: [11, 12],
  elbow: [13, 14],
  wrist: [15, 16],
  hip: [23, 24],
  knee: [25, 26],
  ankle: [27, 28],
}
const rad = (d: number) => (d * Math.PI) / 180
/** 從 vertex 出發、和 vertex→from 夾 deg 度、長 len 的點 */
function place(vertex: Pt, from: Pt, deg: number, len: number): Pt {
  const a = Math.atan2(from[1] - vertex[1], from[0] - vertex[0]) + rad(deg)
  return [vertex[0] + len * Math.cos(a), vertex[1] + len * Math.sin(a)]
}
/** 從 hip 往上、偏離垂直 deg 度、長 len 的點（軀幹） */
const above = (hip: Pt, deg: number, len = 200): Pt => [hip[0] + len * Math.sin(rad(deg)), hip[1] - len * Math.cos(rad(deg))]

/** 每個動作的身體（像素座標）：主角度＝設計的 angle。 */
const BODY: Record<ExerciseId, (p: Pose) => Record<Joint, Pt>> = {
  bicep_curl: ({ angle, lean, arm }) => {
    const hip: Pt = [640, 430]
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, arm, 110)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, angle, 100), knee: [640, 560], ankle: [640, 690] }
  },
  shoulder_press: ({ angle, lean, arm }) => {
    const hip: Pt = [640, 480]
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, arm, 110)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, angle, 100), knee: [640, 590], ankle: [640, 700] }
  },
  lateral_raise: ({ angle, lean }) => {
    const hip: Pt = [640, 480]
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, angle, 110)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, 175, 100), knee: [640, 590], ankle: [640, 700] }
  },
  goblet_squat: ({ angle, lean }) => {
    const ankle: Pt = [640, 680]
    const knee: Pt = [640, 540]
    const hip = place(knee, ankle, angle, 140)
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, 30, 80)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, 60, 70), knee, ankle }
  },
  bent_over_row: ({ angle, lean, arm }) => {
    const hip: Pt = [560, 450]
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, arm, 110)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, angle, 100), knee: [600, 580], ankle: [560, 700] }
  },
}

/** 33 點：visible 那一側 0.95；另一側只有肩、髖看得到（軀幹要用兩側），手腳 0.3。 */
function toFrame(t: number, body: Record<Joint, Pt>, visible: Side): PoseFrame {
  const norm = ([x, y]: Pt, vis: number): Landmark => [x / W, y / H, vis]
  const p = Array.from({ length: 33 }, () => norm(body.shoulder, 0.95))
  for (const j of Object.keys(IDX) as Joint[]) {
    const [near, far] = visible === 'left' ? IDX[j] : [IDX[j][1], IDX[j][0]]
    p[near] = norm(body[j], 0.95)
    p[far] = norm(body[j], j === 'shoulder' || j === 'hip' ? 0.95 : 0.3)
  }
  return { t, p }
}

/** angleNoise：每幀加在主角度上的雜訊（°） */
function synth(exercise: ExerciseId, keys: Key[], visible: Side = 'right', angleNoise = () => 0): PoseFrame[] {
  const times = keys.reduce<number[]>((acc, k, i) => [...acc, i ? acc[i - 1] + k.sec : 0], [])
  const frames: PoseFrame[] = []
  for (let i = 0; i <= Math.round(times.at(-1)! * FPS); i++) {
    const t = i / FPS
    let k = 1
    while (k < keys.length - 1 && times[k] < t) k++
    const u = Math.min(1, Math.max(0, (t - times[k - 1]) / (times[k] - times[k - 1] || 1)))
    const mix = (f: keyof Pose) => keys[k - 1][f] + (keys[k][f] - keys[k - 1][f]) * u
    const pose = { angle: mix('angle') + angleNoise(), lean: mix('lean'), arm: mix('arm') }
    frames.push(toFrame(t, BODY[exercise](pose), visible))
  }
  return frames
}

/** 固定種子的亂數（mulberry32），回 [-1, 1) */
function seeded(seed: number): () => number {
  let s = seed >>> 0
  return () => {
    s = (s + 0x6d2b79f5) >>> 0
    let x = Math.imul(s ^ (s >>> 15), s | 1)
    x ^= x + Math.imul(x ^ (x >>> 7), x | 61)
    return (((x ^ (x >>> 14)) >>> 0) / 4294967296) * 2 - 1
  }
}

/** 每個點的 x、y 各加 ±px 像素的雜訊 */
const shake = (frames: PoseFrame[], px: number, rand: () => number) =>
  frames.map((f) => ({ ...f, p: f.p!.map(([x, y, vis]): Landmark => [x + (rand() * px) / W, y + (rand() * px) / H, vis]) }))

/** 在起點停 0.6 s；每一下：1.0 s 走到 top、downSec（預設 1.5 s）回起點、停 1.0 s。第一下到位在 1.6 s、回到起點 3.1 s。 */
function sequence(rest: Pose, tops: (Pose & { downSec?: number })[]): Key[] {
  const keys: Key[] = [{ sec: 0, ...rest }, { sec: 0.6, ...rest }]
  for (const { downSec = 1.5, ...top } of tops) keys.push({ sec: 1.0, ...top }, { sec: downSec, ...rest }, { sec: 1.0, ...rest })
  return keys
}

const until = (frames: PoseFrame[], t: number) => frames.filter((f) => f.t <= t + 1e-9)
const indexAt = (frames: PoseFrame[], t: number) => frames.findIndex((f) => Math.abs(f.t - t) < 1e-9)

type Case = { rest: Pose; top: Pose; second: Partial<Pose> & { downSec?: number }; fix: CheckId; stability: number }
/** 每個動作兩下：第一下全過；第二下只有 fix 那一項要改。stability＝停在起點時的 ② 值。 */
const CASES: Record<ExerciseId, Case> = {
  bicep_curl: { rest: { angle: 170, lean: 0, arm: 5 }, top: { angle: 45, lean: 0, arm: 5 }, second: { downSec: 0.5 }, fix: 'slow_lower', stability: 5 },
  // 肩推的上臂和軀幹夾角從 85° 動到 175°（> 80°）：不套彎舉的「晃太大當看不到」
  shoulder_press: { rest: { angle: 90, lean: 0, arm: 85 }, top: { angle: 170, lean: 0, arm: 175 }, second: { lean: 30 }, fix: 'no_lean_back', stability: 0 },
  lateral_raise: { rest: { angle: 15, lean: 0, arm: 0 }, top: { angle: 90, lean: 0, arm: 0 }, second: { angle: 120 }, fix: 'not_too_high', stability: 0 },
  goblet_squat: { rest: { angle: 175, lean: 10, arm: 0 }, top: { angle: 85, lean: 25, arm: 0 }, second: { angle: 108 }, fix: 'depth', stability: 10 },
  bent_over_row: { rest: { angle: 170, lean: 45, arm: 100 }, top: { angle: 80, lean: 45, arm: 100 }, second: { lean: 70 }, fix: 'torso_stable', stability: 45 },
}

describe.each(EXERCISE_IDS)('合成序列：%s', (exercise) => {
  const c = CASES[exercise]
  const cfg = EXERCISES[exercise]
  const frames = synth(exercise, sequence(c.rest, [c.top, { ...c.top, ...c.second }]))
  const result = analyze(exercise, frames, W, H)

  it('數到 2 下：第一下全過 100 分；第二下只有一項要改 85 分', () => {
    expect(result.reps).toHaveLength(2)
    const [first, second] = result.reps
    expect(Object.values(outcomes(first))).toEqual(cfg.checks.map(() => 'ok'))
    expect(first.score).toBe(100)
    expect(outcomes(second)).toEqual(Object.fromEntries(cfg.checks.map((s) => [s.id, s.id === c.fix ? 'fix' : 'ok'])))
    expect(second.score).toBe(85)
    expect(first.top).toBeCloseTo(1.6, 1)
    // 結束點是真的回到起點（3.1 s）之後，不是一越過 rest 門檻就結算
    expect(first.end).toBeGreaterThanOrEqual(3.1)
    expect(second.start).toBeGreaterThanOrEqual(first.end)
  })

  it('階段：往到位走 → 到位 → 往起點走 → 在起點', () => {
    expect(analyze(exercise, until(frames, 1.1), W, H).phase).toBe(cfg.phases[0])
    expect(analyze(exercise, until(frames, 1.6), W, H).phase).toBe(cfg.phases[1])
    expect(analyze(exercise, until(frames, 2.4), W, H).phase).toBe(cfg.phases[2])
    expect(result.phase).toBe(cfg.phases[3])
  })

  it('② 穩定度停在起點的值；③ 角速度是主角度每秒變化', () => {
    expect(result.stability.at(-1)).toBeCloseTo(c.stability, 1)
    const upSpeed = (c.top.angle - c.rest.angle) / 1.0
    expect(result.speed[indexAt(frames, 1.1)]).toBeCloseTo(upSpeed, 0)
    expect(result.speed[indexAt(frames, 2.4)]).toBeCloseTo(-upSpeed / 1.5, 0)
  })
})

describe('上臂晃動', () => {
  const rest = { angle: 170, lean: 0, arm: 5 }
  it('彎舉：晃 35–80° 要改；超過 80° 當骨架亂跳，看不到', () => {
    const frames = synth('bicep_curl', sequence(rest, [{ angle: 45, lean: 0, arm: 50 }, { angle: 45, lean: 0, arm: 100 }]))
    const [first, second] = analyze('bicep_curl', frames, W, H).reps
    expect(check(first, 'upper_arm_still')).toMatchObject({ outcome: 'fix', value: expect.closeTo(43, 0) })
    expect(check(second, 'upper_arm_still')).toMatchObject({ outcome: 'unknown', value: null })
    expect(second.score).toBe(100)
  })

  it.each(['lateral_raise', 'shoulder_press'] as const)('%s：上臂動超過 80° 照樣判得出來', (exercise) => {
    const c = CASES[exercise]
    const frames = synth(exercise, sequence(c.rest, [exercise === 'lateral_raise' ? { ...c.top, angle: 105 } : c.top]))
    // 從畫面上的點量上臂（右肩→右肘）和軀幹（右肩→右髖）的夾角
    const armTrunk = frames.map(({ p }) => {
      const [s, e, h] = [p![12], p![14], p![24]].map(([x, y]) => [x * W, y * H])
      const a = Math.atan2(e[1] - s[1], e[0] - s[0]) - Math.atan2(h[1] - s[1], h[0] - s[0])
      return Math.abs((((a * 180) / Math.PI + 540) % 360) - 180)
    })
    expect(Math.max(...armTrunk) - Math.min(...armTrunk)).toBeGreaterThan(80)
    const reps = analyze(exercise, frames, W, H).reps
    expect(reps).toHaveLength(1)
    expect(reps[0].checks.map((x) => x.outcome)).not.toContain('unknown')
  })
})

describe('即時重算：每次拿累積的幀整段重算', () => {
  it('彎舉 8 下、30 fps、每個點 ±6 px 雜訊：每個前綴的次數不會變少，已結算那一下的 end 不變', () => {
    const rest = { angle: 170, lean: 0, arm: 5 }
    const frames = shake(synth('bicep_curl', sequence(rest, Array(8).fill({ angle: 45, lean: 0, arm: 5 }))), 6, seeded(757))
    let prev: Rep[] = []
    let countDrops = 0
    let endChanges = 0
    for (let n = 1; n <= frames.length; n++) {
      const reps = analyze('bicep_curl', frames.slice(0, n), W, H).reps
      if (reps.length < prev.length) countDrops++
      endChanges += reps.filter((r, i) => i < prev.length && r.end !== prev[i].end).length
      prev = reps
    }
    expect({ countDrops, endChanges, reps: prev.length }).toEqual({ countDrops: 0, endChanges: 0, reps: 8 })
  })
})

describe('深蹲：站久了再快速蹲下', () => {
  it.each([1, 2, 4])('先站 %i 秒（175°，±0.5° 雜訊）再 0.4 秒蹲到 85°：「慢慢蹲」要改', (standSec) => {
    const stand = { angle: 175, lean: 10, arm: 0 }
    const keys = [{ sec: 0, ...stand }, { sec: standSec, ...stand }, { sec: 0.4, angle: 85, lean: 25, arm: 0 }, { sec: 1.0, ...stand }, { sec: 1.0, ...stand }]
    const rand = seeded(standSec)
    const reps = analyze('goblet_squat', synth('goblet_squat', keys, 'right', () => rand() * 0.5), W, H).reps
    expect(reps).toHaveLength(1)
    // 下蹲時間從真的開始蹲算（0.4 s；平滑窗讓起點、最低點各可能偏 1 幀），不是從站著時幾秒前的雜訊尖峰算
    const descent = check(reps[0], 'slow_descent')
    expect(descent?.outcome).toBe('fix')
    expect(descent?.value).toBeGreaterThanOrEqual(0.4 - 1e-9)
    expect(descent?.value).toBeLessThanOrEqual(0.4 + 2 / FPS + 1e-9)
  })
})

describe('看不到的點不算', () => {
  const rest = { angle: 170, lean: 0, arm: 5 }
  const top = { angle: 45, lean: 0, arm: 5 }
  const frames = () => synth('bicep_curl', sequence(rest, [top, top]))
  const withVis = (fs: PoseFrame[], idx: number[], vis: number) =>
    fs.map((f) => ({ ...f, p: f.p!.map((q, i): Landmark => (idx.includes(i) ? [q[0], q[1], vis] : q)) }))

  it('可見度 0.5 算、0.49 不算', () => {
    expect(analyze('bicep_curl', withVis(frames(), [16], 0.5), W, H).reps).toHaveLength(2)
    const blind = analyze('bicep_curl', withVis(frames(), [16], 0.49), W, H)
    expect(blind.reps).toHaveLength(0)
    expect(blind.angle.every((a) => a == null)).toBe(true)
    expect(blind.phase).toBeNull()
  })

  it('點在畫面外不算：第二下手腕出畫面，只算 1 下', () => {
    const fs = frames().map((f) => (f.t > 4.1 && f.t < 6.6 ? { ...f, p: f.p!.map((q, i): Landmark => (i === 16 ? [1.05, q[1], q[2]] : q)) } : f))
    expect(analyze('bicep_curl', fs, W, H).reps).toHaveLength(1)
  })

  it('另一側的肩、髖看不到：軀幹擺動判不出來（看不到，不扣分），上臂照算', () => {
    const [rep] = analyze('bicep_curl', withVis(frames(), [11, 23], 0.4), W, H).reps
    expect(outcomes(rep)).toMatchObject({ body_still: 'unknown', upper_arm_still: 'ok', reach_bottom: 'ok' })
    expect(rep.score).toBe(100)
  })

  it('選可見度加總比較高的那一側', () => {
    const result = analyze('bicep_curl', synth('bicep_curl', sequence(rest, [top]), 'left'), W, H)
    expect(result.side).toBe('left')
    expect(result.reps).toHaveLength(1)
  })
})

/**
 * ROY-796 第 2 個 PR：做到一半的這一下（analysis.pending）。
 * - B：到位之後往回走 PEAK_RISE 度以上＝過了到位（pastTop），頁面這時先送 peak（top＝極值那刻）。
 * - A：做到一半就看得出來的檢查（量是「這一下到目前為止的最大」、超過門檻才算錯），一超過就標要改，不等結算。
 * - C：每一下的幅度（rom，整下主角度的最小、最大）；雙手一起做的動作正面拍時量左右差（sym）。
 */
describe('ROY-796：做到一半的這一下（pending）、幅度、左右', () => {
  const rest = { angle: 170, lean: 0, arm: 5 }
  const top = { angle: 45, lean: 0, arm: 5 }
  // 第二下舉的時候上臂往前跑 45°（到位時 arm 50），其他都對
  const frames = synth('bicep_curl', sequence(rest, [top, { ...top, arm: 50 }]))
  const at = (t: number) => analyze('bicep_curl', until(frames, t), W, H)

  it('在起點沒有 pending；離開起點往到位走：有 pending、還沒到位（top 是 null、pastTop false）', () => {
    expect(at(0.5).pending).toBeNull()
    const going = at(1.2).pending
    expect(going).toMatchObject({ top: null, pastTop: false })
    expect(going!.start).toBeCloseTo(0.6, 1)
  })

  it('B：到位那刻還不算過了到位；往回走 8° 以上才算（頁面這時送 peak），top 是極值那刻；結算後沒有 pending', () => {
    expect(PEAK_RISE).toBe(8)
    expect(at(1.6).pending).toMatchObject({ pastTop: false })
    const back = at(1.9).pending
    expect(back).toMatchObject({ pastTop: true })
    expect(back!.top).toBeCloseTo(1.6, 1)
    expect(at(4.0).reps).toHaveLength(1)
    expect(at(4.0).pending).toBeNull()
  })

  it('B：沒舉到到位門檻（彎舉只舉到 70°）：舉的時候不算過了到位；放回起點區（settling）才算，結算前就送 peak', () => {
    const shallow = synth('bicep_curl', sequence(rest, [{ ...top, angle: 70 }]))
    const end = shallow[shallow.length - 1].t
    const seen: { t: number; pastTop: boolean; reps: number }[] = []
    for (let t = 0; t <= end; t += 0.05) {
      const a = analyze('bicep_curl', until(shallow, t), W, H)
      if (a.pending) seen.push({ t, pastTop: a.pending.pastTop, reps: a.reps.length })
    }
    const first = seen.find((s) => s.pastTop)
    expect(first).toBeDefined()
    expect(first!.reps).toBe(0)
    // 舉的時候不算：極值（> 60°，沒過門檻）往回 PEAK_RISE 那刻還不送，要等放回起點區（settling）
    const ang = analyze('bicep_curl', shallow, W, H).angle
    const iMin = ang.reduce<number>((m, a, i) => (a != null && (ang[m] == null || a < ang[m]!) ? i : m), 0)
    expect(ang[iMin]!).toBeGreaterThan(60)
    const iBack = ang.findIndex((a, i) => i > iMin && a != null && a >= ang[iMin]! + PEAK_RISE)
    expect(first!.t - shallow[iBack].t).toBeGreaterThan(0.5)
  })

  it('A：做到一半就看得出來的檢查，每個動作是哪幾條', () => {
    const mid = Object.fromEntries(EXERCISE_IDS.map((ex) => [ex, EXERCISES[ex].checks.filter(isMidCheck).map((c) => c.id)]))
    expect(mid).toEqual({
      bicep_curl: ['upper_arm_still', 'body_still'],
      shoulder_press: ['no_lean_back'],
      lateral_raise: ['not_too_high', 'no_momentum'],
      goblet_squat: ['chest_up'],
      bent_over_row: ['torso_stable'],
    })
  })

  it('A：第一下做到一半都過；第二下舉到一半上臂晃超過門檻就標要改（還沒結算），結算後這一條也要改', () => {
    expect(at(2.0).pending!.checks.map((c) => [c.id, c.outcome])).toEqual([
      ['upper_arm_still', 'ok'],
      ['body_still', 'ok'],
    ])
    const half = at(5.05)
    expect(half.reps).toHaveLength(1)
    expect(half.pending!.checks.find((c) => c.id === 'upper_arm_still')).toMatchObject({ outcome: 'fix', value: expect.any(Number) })
    expect(half.pending!.checks.find((c) => c.id === 'body_still')).toMatchObject({ outcome: 'ok' })
    expect(check(at(9).reps[1], 'upper_arm_still')?.outcome).toBe('fix')
  })

  it('C：每一下的幅度是整下主角度的最小、最大（不只頂點到結束）', () => {
    const [first] = at(9).reps
    // 平滑讓 V 形的極值鈍一點（45° 變約 49°）：最小就是「舉到頂」量到的那個值，最大是起點／結束的 170°
    expect(first.rom!.min).toBe(check(first, 'reach_top')!.value)
    expect(first.rom!.min).toBeCloseTo(49, -1)
    expect(first.rom!.max).toBeGreaterThanOrEqual(check(first, 'reach_bottom')!.value!)
    expect(first.rom!.max).toBeCloseTo(170, 0)
  })

  /** 正面拍：左邊是右邊沿 x＝540 px 鏡像過去（肩寬 200 px、軀幹 200 px），兩側的點都看得到。 */
  function frontal(right: PoseFrame[], left: PoseFrame[]): PoseFrame[] {
    const mirror = (q: Landmark): Landmark => [(2 * 540 - q[0] * W) / W, q[1], 0.95]
    return right.map((f, i) => {
      const p = f.p!.slice()
      for (const j of Object.keys(IDX) as Joint[]) p[IDX[j][0]] = mirror(left[i].p![IDX[j][1]])
      return { ...f, p }
    })
  }

  it('C：左右差只在雙手一起做的動作、正面拍量得到時才有；側面拍是 null；單手也能做的動作（彎舉）不量', () => {
    const c = CASES.shoulder_press
    const right = synth('shoulder_press', sequence(c.rest, [c.top]))
    const even = analyze('shoulder_press', frontal(right, right), W, H).reps[0]
    expect(even.sym!.diff).toBeLessThan(3)
    // 右手少推 40°（只推到 130°）；左右一樣看得清楚時選左邊當主角度，左邊推到頂，照樣算得到這一下
    const lazy = synth('shoulder_press', sequence(c.rest, [{ ...c.top, angle: 130 }]))
    const uneven = analyze('shoulder_press', frontal(lazy, right), W, H).reps[0]
    expect(uneven.sym!.diff).toBeCloseTo(40, -1)
    expect(analyze('shoulder_press', right, W, H).reps[0].sym).toBeNull()
    expect(at(9).reps[0].sym).toBeUndefined()
  })
})

it('每個檢查、階段、② 都有中英文字', () => {
  for (const cfg of Object.values(EXERCISES)) {
    const keys = [...cfg.checks.map((c) => `check_${c.id}`), ...cfg.phases.map((p) => `phase_${p}`), `stability_${cfg.stability}`]
    for (const key of keys) {
      expect(strings.en).toHaveProperty(key)
      expect(strings.zh).toHaveProperty(key)
    }
  }
})
