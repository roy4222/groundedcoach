/// <reference types="node" />
// 讀 repo 根目錄的動作檔（motions/）與 C1 逐幀範例（contracts/fixtures/），需要 Node 的型別。
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { parseMotion } from '@/preview/motion-format'
import { poseToJointPositions } from '@/preview/pose'
import { alignToUser, cameraFor, HIPS, SHOULDERS, userKeypoints, type UserKeypoints } from './align'
import { drawSkeleton } from './draw'
import { type KnownView, type Pose2d, projectPose, type Pt } from './project'
import { splitTrack, timeToPhase, type RepTiming } from './time'

const ROOT = new URL('../../../../../', import.meta.url)
const curl = parseMotion(readFileSync(new URL('motions/bicep_curl.json', ROOT), 'utf8'))
type Frame = { t_sec: number; kp: number[][]; in_frame?: boolean[] | null }
const series = JSON.parse(readFileSync(new URL('contracts/fixtures/series/bicep_curl_6reps.json', ROOT), 'utf8')) as {
  keypoint_names: string[]
  frames: Frame[]
  reps: (RepTiming & { rep: number })[]
}

/** 範例影片 240×320 放大成 600×800，左上留白 20／10（像 object-fit: contain 的留白）。 */
const RECT = { x: 20, y: 10, w: 600, h: 800 }
const mid = (pts: Pt[]): Pt => ({ x: pts.reduce((s, p) => s + p.x, 0) / pts.length, y: pts.reduce((s, p) => s + p.y, 0) / pts.length })
const dist = (a: Pt, b: Pt) => Math.hypot(a.x - b.x, a.y - b.y)
const pick = (pose: Pose2d, names: readonly string[]) => names.map((n) => pose[n]!)
const torso = (pose: Pose2d) => dist(mid(pick(pose, SHOULDERS)), mid(pick(pose, HIPS)))
const userOf = (f: Frame) => userKeypoints(f.kp, series.keypoint_names, RECT, f.in_frame)
const repAt = (t: number) => [...series.reps].reverse().find((r) => r.t_start <= t) ?? series.reps[0]!

/** 範例第一幀（右手彎舉，髖肩都看得到）改幾個點，做成各種情況。 */
function user(edit: (u: UserKeypoints) => void = () => {}): UserKeypoints {
  const u = structuredClone(userOf(series.frames[0]!))
  edit(u)
  return u
}
const ghostFront = () => projectPose(poseToJointPositions(curl, 0), 'front')

describe('projectPose：依視角投影', () => {
  const wristMove = (view: KnownView) => {
    // 底部（進度 0）→ 前臂接近水平（進度 0.25，肘角約 90°）
    const [bottom, mid] = [0, 0.25].map((phase) => projectPose(poseToJointPositions(curl, phase), view).right_wrist!)
    return { dx: mid!.x - bottom!.x, dy: mid!.y - bottom!.y }
  }

  it('彎舉從底部到前臂水平，側面與正面投影的手腕水平位移方向不同', () => {
    const front = wristMove('front')
    const side = wristMove('side')
    console.log(`右手腕位移（人偶單位）正面 dx=${front.dx.toFixed(4)} dy=${front.dy.toFixed(4)}；側面 dx=${side.dx.toFixed(4)} dy=${side.dy.toFixed(4)}`)
    // 側面：手往前（人偶面向畫面右邊）也往上；正面：只往上，水平幾乎不動
    expect(side.dx).toBeGreaterThan(0.2)
    expect(Math.abs(front.dx)).toBeLessThan(0.01)
    expect(side.dy).toBeLessThan(-0.1)
    expect(front.dy).toBeLessThan(-0.1)
    const angle = (v: { dx: number; dy: number }) => (Math.atan2(v.dy, v.dx) * 180) / Math.PI
    expect(Math.abs(angle(side) - angle(front))).toBeGreaterThan(30)
  })

  it('鏡像時水平方向相反、垂直不變；斜前方在正面和側面之間', () => {
    const joints = poseToJointPositions(curl, 0.5)
    const side = projectPose(joints, 'side')
    const mirrored = projectPose(joints, { yawDeg: 90, mirror: true })
    expect(mirrored.right_wrist!.x).toBeCloseTo(-side.right_wrist!.x, 9)
    expect(mirrored.right_wrist!.y).toBeCloseTo(side.right_wrist!.y, 9)
    const w34 = wristMove('34')
    expect(w34.dx).toBeGreaterThan(0.05)
    expect(w34.dx).toBeLessThan(wristMove('side').dx)
  })

  it('正面：人偶的左肩在畫面右邊；y 朝下（頭在腳上面＝y 比較小）', () => {
    const p = ghostFront()
    expect(p.left_shoulder!.x).toBeGreaterThan(p.right_shoulder!.x)
    expect(p.head!.y).toBeLessThan(p.left_ankle!.y)
  })
})

describe('alignToUser：髖中點當錨點、軀幹長當比例', () => {
  it('範例 203 幀 × 三種視角：髖中點誤差小於 2 像素、軀幹長比例誤差小於 5%', () => {
    let maxHip = 0
    let maxRatio = 0
    let n = 0
    for (const view of ['front', 'side', '34'] as const)
      for (const f of series.frames) {
        const u = userOf(f)
        const ghost = projectPose(poseToJointPositions(curl, timeToPhase(f.t_sec, repAt(f.t_sec))), cameraFor(view, u))
        const r = alignToUser(ghost, u)
        if (!r.ok) throw new Error(`${view} t=${f.t_sec} 對不起來：${r.reason}`)
        const userHip = mid(pick(u, HIPS))
        maxHip = Math.max(maxHip, dist(mid(pick(r.points, HIPS)), userHip))
        maxRatio = Math.max(maxRatio, Math.abs(torso(r.points) / torso(u) - 1))
        n++
      }
    console.log(`對齊 ${n} 次：髖中點最大誤差 ${maxHip.toExponential(2)} px、軀幹長比例最大誤差 ${(maxRatio * 100).toExponential(2)}%`)
    expect(maxHip).toBeLessThan(2)
    expect(maxRatio).toBeLessThan(0.05)
  })

  it('本人往旁邊站、離鏡頭近一倍：標準姿勢跟著移、跟著放大', () => {
    const near = user((u) => {
      for (const p of Object.values(u)) {
        p.x = 100 + (p.x - 100) * 2
        p.y = 50 + (p.y - 50) * 2
      }
    })
    const a = alignToUser(ghostFront(), user())
    const b = alignToUser(ghostFront(), near)
    if (!a.ok || !b.ok) throw new Error('應該對得起來')
    expect(b.scale / a.scale).toBeCloseTo(2, 6)
    expect(dist(b.anchor, mid(pick(near, HIPS)))).toBeLessThan(1e-6)
  })

  describe('先紅後綠：髖或肩看不到就回「無法對齊」，不硬畫', () => {
    it('條件足夠（髖肩信心夠、都在畫面內）時正常回傳', () => {
      expect(alignToUser(ghostFront(), user()).ok).toBe(true)
    })

    it.each([...HIPS, ...SHOULDERS])('%s 信心低於門檻 → 無法對齊（low_confidence）', (name) => {
      const r = alignToUser(ghostFront(), user((u) => void (u[name]!.score = 0.29)))
      expect(r).toEqual({ ok: false, reason: 'low_confidence', joints: [name] })
    })

    it('髖信心很高但後端標了 in_frame=false → 無法對齊（out_of_frame）', () => {
      const f = structuredClone(series.frames[0]!)
      f.in_frame = f.kp.map((_, i) => series.keypoint_names[i] !== 'left_hip')
      f.kp[series.keypoint_names.indexOf('left_hip')]![2] = 0.99
      const r = alignToUser(ghostFront(), userOf(f))
      expect(r).toEqual({ ok: false, reason: 'out_of_frame', joints: ['left_hip'] })
    })

    it('髖信心很高但被夾到畫面邊上（y=1）、沒有 in_frame → 一樣當畫面外', () => {
      const f = structuredClone(series.frames[0]!)
      for (const n of HIPS) f.kp[series.keypoint_names.indexOf(n)] = [1, 0.5, 0.95]
      const r = alignToUser(ghostFront(), userOf(f))
      expect(r).toEqual({ ok: false, reason: 'out_of_frame', joints: ['left_hip', 'right_hip'] })
    })

    it('同時有畫面外和信心低：先講畫面外', () => {
      const r = alignToUser(ghostFront(), user((u) => {
        u.left_hip!.inFrame = false
        u.right_shoulder!.score = 0.1
      }))
      expect(r).toMatchObject({ ok: false, reason: 'out_of_frame', joints: ['left_hip'] })
    })

    it('側面（allowOneSide）：遠側的髖肩看不到時用近側的對；近側也看不到才無法對齊', () => {
      const far = user((u) => {
        u.left_hip!.score = 0.1
        u.left_shoulder!.score = 0.1
      })
      const ghost = projectPose(poseToJointPositions(curl, 0), 'side')
      expect(alignToUser(ghost, far).ok).toBe(false)
      const r = alignToUser(ghost, far, { allowOneSide: true })
      if (!r.ok) throw new Error(r.reason)
      expect(dist(r.points.right_hip!, far.right_hip!)).toBeLessThan(1e-6)
      far.right_hip!.inFrame = false
      expect(alignToUser(ghost, far, { allowOneSide: true })).toMatchObject({ ok: false, reason: 'out_of_frame' })
    })

    it('側面：髖夠用（右髖看得到）、兩肩都看不清楚 → 原因講兩肩，不講用不到的左髖', () => {
      const u = user((u) => {
        u.left_hip!.inFrame = false
        u.left_shoulder!.score = 0.1
        u.right_shoulder!.score = 0.1
      })
      const ghost = projectPose(poseToJointPositions(curl, 0), 'side')
      expect(alignToUser(ghost, u, { allowOneSide: true })).toEqual({
        ok: false,
        reason: 'low_confidence',
        joints: ['left_shoulder', 'right_shoulder'],
      })
    })

    it('本人在畫面上太小（軀幹不到 8 px）→ 無法對齊（too_small）', () => {
      const tiny = userKeypoints(series.frames[0]!.kp, series.keypoint_names, { x: 0, y: 0, w: 15, h: 20 })
      expect(alignToUser(ghostFront(), tiny)).toMatchObject({ ok: false, reason: 'too_small' })
    })
  })
})

describe('cameraFor：從本人的 2D 點判斷朝向', () => {
  const at = (pts: Record<string, readonly [number, number]>): UserKeypoints =>
    Object.fromEntries(Object.entries(pts).map(([k, [x, y]]) => [k, { x, y, score: 0.9, inFrame: true }]))
  const body = { left_hip: [110, 300], right_hip: [90, 300], left_shoulder: [120, 200], right_shoulder: [80, 200] } as const
  const swap = (pts: Record<string, readonly [number, number]>) =>
    Object.fromEntries(Object.entries(pts).map(([k, [x, y]]) => [k, [200 - x, y] as [number, number]]))

  it('正面：左肩在畫面右邊不鏡像，在左邊就鏡像', () => {
    expect(cameraFor('front', at({ ...body }))).toEqual({ yawDeg: 0, mirror: false })
    expect(cameraFor('front', at(swap(body)))).toEqual({ yawDeg: 0, mirror: true })
  })

  it('側面：鼻子在肩的右邊＝面向右（不鏡像），在左邊就鏡像', () => {
    const side = { left_shoulder: [100, 200], right_shoulder: [101, 200], left_hip: [100, 300], right_hip: [101, 300] } as const
    expect(cameraFor('side', at({ ...side, nose: [140, 150] }))).toEqual({ yawDeg: 90, mirror: false })
    expect(cameraFor('side', at({ ...side, nose: [60, 150] }))).toEqual({ yawDeg: 90, mirror: true })
  })

  it('斜前方：左右順序和面向各自決定（四種組合）', () => {
    expect(cameraFor('34', at({ ...body, nose: [130, 150] }))).toEqual({ yawDeg: 45, mirror: false })
    expect(cameraFor('34', at({ ...body, nose: [70, 150] }))).toEqual({ yawDeg: -45, mirror: false })
    expect(cameraFor('34', at({ ...swap(body), nose: [70, 150] }))).toEqual({ yawDeg: 45, mirror: true })
    expect(cameraFor('34', at({ ...swap(body), nose: [130, 150] }))).toEqual({ yawDeg: -45, mirror: true })
  })
})

describe('timeToPhase：時間 → 動作進度', () => {
  const rep = series.reps[0]! // 1.2–4.02：上升 1.2–2.25、頂點 2.25–2.4、下放 2.4–3.82、底部 3.82–4.02

  it('一下的起點進度是 0、終點是 1', () => {
    expect(timeToPhase(rep.t_start, rep)).toBe(0)
    expect(timeToPhase(rep.t_end, rep)).toBe(1)
  })

  it('照階段時間分段：上升一半 0.25、頂點停在 0.5、下放一半 0.75、底部停在 1', () => {
    expect(timeToPhase(1.725, rep)).toBeCloseTo(0.25, 9)
    expect(timeToPhase(2.3, rep)).toBe(0.5)
    expect(timeToPhase(3.11, rep)).toBeCloseTo(0.75, 9)
    expect(timeToPhase(3.9, rep)).toBe(1)
  })

  it('這一下之前是 0、之後是 1；整下只增不減', () => {
    expect(timeToPhase(0.2, rep)).toBe(0)
    expect(timeToPhase(9, rep)).toBe(1)
    let prev = -1
    for (let t = rep.t_start; t <= rep.t_end; t += 0.01) {
      const p = timeToPhase(t, rep)
      expect(p).toBeGreaterThanOrEqual(prev)
      prev = p
    }
  })

  it('節奏不同的每一下：各自的頂點都對到 0.5', () => {
    const withTop = series.reps.filter((r) => r.phases.some((p) => p.name === 'top'))
    expect(withTop.length).toBe(6)
    for (const r of withTop) {
      const top = r.phases.find((p) => p.name === 'top')!
      expect(timeToPhase((top.t_start + top.t_end) / 2, r)).toBe(0.5)
    }
  })

  it('只偵測到一段會動的階段：在前半當去程（0→0.5，之後停在頂點），在後半當回程（0.5→1）', () => {
    const onlyUp: RepTiming = { t_start: 0, t_end: 4, phases: [{ name: 'bottom', t_start: 0, t_end: 0.5 }, { name: 'ascent', t_start: 0.5, t_end: 1.5 }, { name: 'top', t_start: 1.5, t_end: 4 }] }
    expect(timeToPhase(1, onlyUp)).toBeCloseTo(0.25, 9)
    expect(timeToPhase(3, onlyUp)).toBe(0.5)
    const onlyDown: RepTiming = { t_start: 0, t_end: 4, phases: [{ name: 'top', t_start: 0, t_end: 2.5 }, { name: 'descent', t_start: 2.5, t_end: 3.5 }] }
    expect(timeToPhase(1, onlyDown)).toBe(0.5)
    expect(timeToPhase(3, onlyDown)).toBeCloseTo(0.75, 9)
  })

  it('沒有階段資料時整下照時間線性走', () => {
    expect(timeToPhase(2, { t_start: 1, t_end: 3, phases: [] })).toBeCloseTo(0.5, 9)
  })
})

describe('splitTrack：軌跡切成已播放／還沒播', () => {
  const pts = [0, 1, 2, 3].map((t) => ({ t_sec: t, x: t / 10, y: 0.5 }))

  it('t 在中間：已播放到 t（內插），還沒播從 t 接下去', () => {
    const s = splitTrack(pts, 0, 3, 1.5)
    expect(s.now).toMatchObject({ t_sec: 1.5, y: 0.5 })
    expect(s.now!.x).toBeCloseTo(0.15, 9)
    expect(s.played.map((p) => p.t_sec)).toEqual([0, 1, 1.5])
    expect(s.rest.map((p) => p.t_sec)).toEqual([1.5, 2, 3])
  })

  it('還沒開始全都沒播；播完全都播了；只取 t0–t1 這一段', () => {
    expect(splitTrack(pts, 1, 3, 0.5)).toMatchObject({ played: [], now: null })
    expect(splitTrack(pts, 1, 3, 0.5).rest.map((p) => p.t_sec)).toEqual([1, 2, 3])
    expect(splitTrack(pts, 0, 2, 5).played.map((p) => p.t_sec)).toEqual([0, 1, 2])
    expect(splitTrack(pts, 0, 2, 5).rest).toEqual([])
    expect(splitTrack(pts, 0, 2, 5).now).toBeNull() // 這一下播完了（兩下之間）：沒有「現在位置」
    expect(splitTrack(pts, 0, 2, 2).now).toEqual(pts[2])
  })
})

describe('drawSkeleton', () => {
  function fakeCtx() {
    const calls: string[] = []
    const ctx = new Proxy({} as Record<string, unknown>, {
      get: (target, key: string) => (key in target ? target[key] : (...args: unknown[]) => void calls.push(`${key}(${args.join(',')})`)),
      set: (target, key: string, value) => {
        target[key] = value
        calls.push(`${key}=${value}`)
        return true
      },
    })
    return { ctx: ctx as unknown as CanvasRenderingContext2D, calls }
  }

  it('只畫兩端都有點的線，回傳畫了的點，照樣式設透明度', () => {
    const { ctx, calls } = fakeCtx()
    const drawn = drawSkeleton(
      ctx,
      { left_shoulder: { x: 0, y: 0 }, left_elbow: { x: 0, y: 10 }, right_wrist: { x: 5, y: 5 } },
      { color: '#f00', width: 3, alpha: 0.5 },
    )
    expect(Object.keys(drawn).sort()).toEqual(['left_elbow', 'left_shoulder'])
    expect(calls.filter((c) => c.startsWith('lineTo'))).toEqual(['lineTo(0,10)'])
    expect(calls).toContain('globalAlpha=0.5')
  })

  it('沒有任何一條線畫得出來時什麼都不畫', () => {
    const { ctx, calls } = fakeCtx()
    expect(drawSkeleton(ctx, { head: { x: 1, y: 1 } }, { color: '#f00', width: 3 })).toEqual({})
    expect(calls.filter((c) => c.startsWith('stroke'))).toEqual([])
  })
})
