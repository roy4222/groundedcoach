/// <reference types="node" />
// 這支測試要讀後端的規則檔（JSON），需要 Node 的型別。
import { existsSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { analyze, FACING_MIN_SPLIT, FRONT_BOTTOM_NEAR, FRONT_MAX_UNSEEN, isMidCheck, RISE_SUSTAIN_SEC } from './engine'
import { EXERCISE_IDS, EXERCISES, MIRRORS, type Joint } from './exercises'
import { H, IDX, lungeShin, sequence, synth, until, W, type Key, type Pose } from './fixtures/synth'
import { BACKEND_RULE, hasBackendRules, NO_QUESTION_BANK } from './repJudge'
import type { CheckId, ExerciseId, Landmark, Metric, PoseFrame, Rep, Side } from './types'

/**
 * 徒手三個動作的即時規則（ROY-785 PR4）：深蹲、扶牆挺身、弓箭步。合成骨架見 ./fixtures/synth.ts（arm 的意思每個動作不一樣）。
 * - 前端門檻和後端 rules.json 一致（直接讀三個規則檔比對）。
 * - 每個動作做對 N 下計 N 下；每條規則故意做錯，那一下只有那一條標要改，方向對（例：弓箭步膝蓋往前推太多才標，蹲不夠不標）。
 * - 看不到的關節判看不到（unknown），不扣分。
 */

type FormCheck = { id: string; feature: string; op: string; value: number; min_duration_sec?: number; required_view: string[]; applicable_views: string[]; value_status: string }
type Rules = {
  counter: { feature: string; enter_threshold: number; exit_threshold: number; direction: string; max_invisible_ratio: number }
  form_checks: FormCheck[]
}
const BODYWEIGHT = ['squat', 'wall_push_up', 'lunge'] as const
const backendFile = (exercise: string, file: string) => readFileSync(new URL(`../../../../groundedcoach/exercises/${exercise}/${file}`, import.meta.url), 'utf8')
const backend = (exercise: string) => JSON.parse(backendFile(exercise, 'rules.json')) as Rules
/** 後端外掛 features.py 裡的常數（`NAME = 0.5` 這一行） */
const pyConst = (exercise: string, name: string) => Number(new RegExp(`^${name} = ([\\d.]+)`, 'm').exec(backendFile(exercise, 'features.py'))?.[1])

/** 前端的量 → 後端的特徵（feature）。主角度最小照計次的特徵：膝角是 min_knee、肘角是 min_elbow。 */
const FEATURE: Partial<Record<Metric, (counter: string) => string>> = {
  min_angle: (counter) => ({ knee_angle: 'min_knee', elbow_angle: 'min_elbow' })[counter] ?? '?',
  trunk_tilt_max: () => 'max_trunk_tilt',
  trunk_shin_diff: () => 'trunk_shin_diff_deg',
  hip_rise_ratio: () => 'hip_shoulder_rise_ratio',
  body_line_min: () => 'min_body_line',
  front_thigh_min: () => 'min_front_thigh_angle',
  front_shin_tilt: () => 'front_shin_tilt_deg',
}
/** 計次的特徵 → 主角度的三個點 */
const COUNTER_JOINTS: Record<string, Joint[]> = { knee_angle: ['hip', 'knee', 'ankle'], elbow_angle: ['shoulder', 'elbow', 'wrist'] }
/** 瀏覽器寫通過條件、後端寫要改條件：比較方向相反 */
const FLIP: Record<string, string> = { '<': '>', '>': '<', '>=': '<' }
/** 後端有、即時頁刻意不判的規則（PR 寫明理由）：深蹲的膝蓋內夾只在正面拍判，三個動作的即時頁都從側面拍 */
const NOT_LIVE: Record<string, string[]> = { squat: ['knee_valgus'], wall_push_up: [], lunge: [] }

describe('前端門檻和後端 rules.json 一致（徒手三個動作）', () => {
  it.each(BODYWEIGHT)('%s：計次的特徵、到位（enter）、回到起點（exit）、方向和後端 counter 一樣', (ex) => {
    const { counter } = backend(ex)
    const cfg = EXERCISES[ex]
    expect(cfg.joints).toEqual(COUNTER_JOINTS[counter.feature])
    expect(cfg.active, '到位＝enter_threshold').toBe(counter.enter_threshold)
    expect(cfg.rest, '回到起點＝exit_threshold').toBe(counter.exit_threshold)
    expect(counter.direction).toBe('down_then_up')
    expect(cfg.dir).toBe('down')
    expect(cfg.eccFirst, '先下後上：前半段是離心').toBe(true)
  })

  it.each(BODYWEIGHT)('%s：每條前端檢查對到一條後端規則：同一個量、同一個門檻、方向相反；後端每條都有對到（刻意不判的列明）', (ex) => {
    const { counter, form_checks } = backend(ex)
    const map = MIRRORS[ex]!
    const cfg = EXERCISES[ex]
    expect(Object.keys(map).sort(), '每條前端檢查都有對照、沒有多的').toEqual(cfg.checks.map((c) => c.id).sort())
    for (const spec of cfg.checks) {
      const fc = form_checks.find((r) => r.id === map[spec.id])
      expect(fc, `${ex}.${spec.id} → ${map[spec.id]}`).toBeDefined()
      expect(FEATURE[spec.metric]?.(counter.feature), `${ex}.${spec.id} 量的東西`).toBe(fc!.feature)
      expect(spec.limit, `${ex}.${spec.id} 門檻`).toBe(fc!.value)
      expect(FLIP[spec.op], `${ex}.${spec.id} 比較`).toBe(fc!.op)
      expect(fc!.value_status).toBe('proposed')
      expect(fc!.applicable_views, `${ex}.${fc!.id} 側拍判得到`).toContain('side')
      if (fc!.min_duration_sec != null) expect(RISE_SUSTAIN_SEC, `${ex}.${fc!.id} 要連續多久`).toBe(fc!.min_duration_sec)
    }
    const mirrored = new Set(Object.values(map))
    const rest = form_checks.filter((r) => !mirrored.has(r.id))
    expect(rest.map((r) => r.id)).toEqual(NOT_LIVE[ex])
    for (const r of rest) expect(r.applicable_views, `${ex}.${r.id} 即時頁不判：側拍本來就判不了`).not.toContain('side')
  })

  it.each(BODYWEIGHT)('%s：不問決策模型（沒有題庫）：BACKEND_RULE 是空的', (ex) => {
    expect(BACKEND_RULE[ex]).toEqual({})
    expect(hasBackendRules(ex)).toBe(false)
  })

  it('同意框照實寫（ROY-785 PR5b）：NO_QUESTION_BANK＝後端沒有 questions.json 的動作；肩推即時頁不問模型，但有題庫（上傳後照樣問）', () => {
    const noBank = EXERCISE_IDS.filter((ex) => !existsSync(new URL(`../../../../groundedcoach/exercises/${ex}/questions.json`, import.meta.url)))
    expect(noBank.sort()).toEqual([...NO_QUESTION_BANK].sort())
    expect([...NO_QUESTION_BANK].sort()).toEqual([...BODYWEIGHT].sort())
    expect(hasBackendRules('shoulder_press')).toBe(false)
    expect(NO_QUESTION_BANK.has('shoulder_press')).toBe(false)
  })

  it('弓箭步前腿的三個數和後端一樣：判面向的兩腳踝距離、看不清楚的幀最多幾成、最低點前後幾幀（ROY-785 PR5b）', () => {
    expect(FACING_MIN_SPLIT, 'lunge/features.py 的 FACING_MIN_SPLIT').toBe(pyConst('lunge', 'FACING_MIN_SPLIT'))
    expect(FRONT_BOTTOM_NEAR, 'lunge/features.py 的 BOTTOM_NEAR_FRAMES').toBe(pyConst('lunge', 'BOTTOM_NEAR_FRAMES'))
    expect(FRONT_MAX_UNSEEN, 'lunge/rules.json 的 counter.max_invisible_ratio').toBe(backend('lunge').counter.max_invisible_ratio)
  })

  it('做到一半就看得出來的：深蹲、弓箭步的上身前傾（最大傾角只會變大）、扶牆挺身的身體直線（最小只會變小）', () => {
    expect(Object.fromEntries(BODYWEIGHT.map((ex) => [ex, EXERCISES[ex].checks.filter(isMidCheck).map((c) => c.id)]))).toEqual({
      squat: ['chest_up'],
      wall_push_up: ['body_straight'],
      lunge: ['chest_up'],
    })
  })
})

const outcomes = (rep: Rep) => Object.fromEntries(rep.checks.map((c) => [c.id, c.outcome]))
const value = (rep: Rep, id: CheckId) => rep.checks.find((c) => c.id === id)!.value
/** 這一下只有 fix 這一條要改，其他都通過（fix 不給＝全部通過） */
const only = (ex: ExerciseId, fix?: CheckId) => Object.fromEntries(EXERCISES[ex].checks.map((c) => [c.id, c.id === fix ? 'fix' : 'ok']))
const run = (ex: ExerciseId, frames: PoseFrame[]) => analyze(ex, frames, W, H)
/** 把某幾個點的可見度改掉（看不到） */
const hide = (frames: PoseFrame[], idx: number[], vis = 0.3) => frames.map((f) => ({ ...f, p: f.p!.map((q, i): Landmark => (idx.includes(i) ? [q[0], q[1], vis] : q)) }))

describe('深蹲（squat）', () => {
  const rest: Pose = { angle: 178, lean: 5, arm: 2 }
  const good: Pose = { angle: 88, lean: 35, arm: 35 }

  it('做對 5 下計 5 下，每一下每條都通過、100 分；到位那一刻上身和小腿一樣斜，差不到 15°', () => {
    const r = run('squat', synth('squat', sequence(rest, Array(5).fill(good))))
    expect(r.reps).toHaveLength(5)
    for (const rep of r.reps) {
      expect(outcomes(rep)).toEqual(only('squat'))
      expect(rep.score).toBe(100)
      expect(value(rep, 'shin_parallel')!).toBeLessThan(3)
      // 站起來時上身變直，肩升得比髖快：髖÷肩的上升速度不到 1
      expect(value(rep, 'hips_with_chest')!).toBeLessThan(1)
    }
  })

  it('蹲不夠深（膝角最小約 112°，還是算一下）：只標「蹲夠深」', () => {
    const [ok, shallow] = run('squat', synth('squat', sequence(rest, [good, { ...good, angle: 108 }]))).reps
    expect(outcomes(ok)).toEqual(only('squat'))
    expect(outcomes(shallow)).toEqual(only('squat', 'depth'))
    expect(value(shallow, 'depth')!).toBeGreaterThan(100)
  })

  it('上身前傾 58°（小腿也斜 50°，兩個還是平行）：只標「上身不前傾」', () => {
    const [rep] = run('squat', synth('squat', sequence(rest, [{ ...good, lean: 58, arm: 50 }]))).reps
    expect(outcomes(rep)).toEqual(only('squat', 'chest_up'))
    expect(value(rep, 'chest_up')!).toBeGreaterThan(50)
  })

  it('軀幹和小腿不平行：上身比小腿直（15° 對 35°）或比小腿斜（45° 對 20°）都標；差 10° 不標', () => {
    const reps = run('squat', synth('squat', sequence(rest, [{ ...good, lean: 15 }, { ...good, lean: 45, arm: 20 }, { ...good, lean: 25 }]))).reps
    expect(reps.map(outcomes)).toEqual([only('squat', 'shin_parallel'), only('squat', 'shin_parallel'), only('squat')])
    // 平滑讓到位那一幀的角度鈍一點（前後各 2 幀平均）：差 1° 以內
    expect(Math.abs(value(reps[0], 'shin_parallel')! - 20)).toBeLessThan(1)
    expect(Math.abs(value(reps[1], 'shin_parallel')! - 25)).toBeLessThan(1)
  })

  /** 起身時先停在膝角 133°、上身往前倒到 lean（屁股先往上、胸口沒跟上），再站直 */
  const hipsFirst = (lean: number): Key[] => [
    { sec: 0, ...rest },
    { sec: 0.6, ...rest },
    { sec: 1.0, angle: 88, lean: 30, arm: 32 },
    { sec: 0.6, angle: 133, lean, arm: 15 },
    { sec: 0.9, ...rest },
    { sec: 1.0, ...rest },
  ]

  it('起身時屁股先起來（上身越來越前傾、肩幾乎不動）：只標「髖和胸一起起身」；上身角度不變一起起來的不標', () => {
    const [first] = run('squat', synth('squat', hipsFirst(48))).reps
    expect(outcomes(first)).toEqual(only('squat', 'hips_with_chest'))
    expect(value(first, 'hips_with_chest')!).toBeGreaterThan(1.5)
    const [same] = run('squat', synth('squat', hipsFirst(30))).reps
    expect(outcomes(same)).toEqual(only('squat'))
  })

  it('髖先抬只持續不到 0.2 秒（後端的 min_duration_sec）不算', () => {
    // 前傾那段縮到 0.15 秒：髖÷肩的比值超過 1.5 的時間不夠長
    const keys = hipsFirst(48).map((k, i) => (i === 3 ? { ...k, sec: 0.15 } : k))
    const [rep] = run('squat', synth('squat', keys)).reps
    expect(rep.checks.find((c) => c.id === 'hips_with_chest')!.outcome).toBe('ok')
  })

  it('另一側的肩看不到：上身前傾、軀幹和小腿判不出來（看不到，不扣分）；蹲夠深、髖先抬照判', () => {
    const [rep] = run('squat', hide(synth('squat', sequence(rest, [good])), [11])).reps
    expect(outcomes(rep)).toEqual({ depth: 'ok', chest_up: 'unknown', shin_parallel: 'unknown', hips_with_chest: 'ok' })
    expect(rep.score).toBe(100)
  })

  it('做到一半（還沒站起來）上身就前傾超過門檻：先標要改', () => {
    const frames = synth('squat', sequence(rest, [{ ...good, lean: 58, arm: 50 }]))
    const half = run('squat', until(frames, 1.7))
    expect(half.reps).toHaveLength(0)
    expect(half.pending!.checks).toEqual([expect.objectContaining({ id: 'chest_up', outcome: 'fix' })])
  })
})

describe('扶牆挺身（wall_push_up）', () => {
  const rest: Pose = { angle: 170, lean: 25, arm: 0 }
  const good: Pose = { angle: 95, lean: 25, arm: 0 }

  it('做對 5 下計 5 下，每一下每條都通過；身體直線約 180°', () => {
    const reps = run('wall_push_up', synth('wall_push_up', sequence(rest, Array(5).fill(good)))).reps
    expect(reps).toHaveLength(5)
    for (const rep of reps) {
      expect(outcomes(rep)).toEqual(only('wall_push_up'))
      expect(value(rep, 'body_straight')!).toBeCloseTo(180, 0)
    }
  })

  it('手肘只彎到約 118°（還是算一下）：只標「手肘彎夠」；彎到 95° 不標', () => {
    const [deep, shallow] = run('wall_push_up', synth('wall_push_up', sequence(rest, [good, { ...good, angle: 118 }]))).reps
    expect(outcomes(deep)).toEqual(only('wall_push_up'))
    expect(outcomes(shallow)).toEqual(only('wall_push_up', 'bend_enough'))
    expect(value(shallow, 'bend_enough')!).toBeGreaterThan(110)
  })

  it('身體在髖折 25°（直線剩 155°）：只標「身體成一直線」；折 15°（165°）不標', () => {
    const [bad, slight] = run('wall_push_up', synth('wall_push_up', sequence(rest, [{ ...good, arm: 25 }, { ...good, arm: 15 }]))).reps
    expect(outcomes(bad)).toEqual(only('wall_push_up', 'body_straight'))
    expect(Math.abs(value(bad, 'body_straight')! - 155)).toBeLessThan(1) // 平滑：差 1° 以內
    expect(outcomes(slight)).toEqual(only('wall_push_up'))
  })

  it('身體直線做到一半就看得出來：還沒推回去就標要改', () => {
    const frames = synth('wall_push_up', sequence(rest, [{ ...good, arm: 25 }]))
    const half = run('wall_push_up', until(frames, 1.7))
    expect(half.reps).toHaveLength(0)
    expect(half.pending!.checks).toEqual([expect.objectContaining({ id: 'body_straight', outcome: 'fix' })])
    expect(run('wall_push_up', until(synth('wall_push_up', sequence(rest, [good])), 1.7)).pending!.checks[0].outcome).toBe('ok')
  })

  it('腳踝看不到（出畫面或被擋）：身體直線看不到、不扣分，照樣計次、判手肘', () => {
    const reps = run('wall_push_up', hide(synth('wall_push_up', sequence(rest, [good, { ...good, angle: 118 }])), [27, 28])).reps
    expect(reps.map(outcomes)).toEqual([
      { bend_enough: 'ok', body_straight: 'unknown' },
      { bend_enough: 'fix', body_straight: 'unknown' },
    ])
    expect(reps[0].score).toBe(100)
  })
})

describe('弓箭步（lunge）', () => {
  const rest: Pose = { angle: 175, lean: 5, arm: 5 }
  const good: Pose = { angle: 88, lean: 8, arm: 8 }

  it('做對 5 下計 5 下，每一下每條都通過；最低點前腿大腿接近水平、小腿接近直立', () => {
    const reps = run('lunge', synth('lunge', sequence(rest, Array(5).fill(good)))).reps
    expect(reps).toHaveLength(5)
    for (const rep of reps) {
      expect(outcomes(rep)).toEqual(only('lunge'))
      expect(value(rep, 'lunge_low')!).toBeLessThan(12)
      expect(value(rep, 'shin_upright')!).toBeCloseTo(8, 0)
    }
  })

  it('蹲不夠低（前腿大腿高於水平約 33°）：只標「弓步蹲夠低」，不會連「前膝」也標', () => {
    const [rep] = run('lunge', synth('lunge', sequence(rest, [{ ...good, angle: 115 }]))).reps
    expect(outcomes(rep)).toEqual(only('lunge', 'lunge_low'))
    expect(value(rep, 'lunge_low')!).toBeGreaterThan(20)
  })

  it('前膝往前推太多（小腿前傾 40°，大腿照樣蹲到接近水平）：只標「前腿小腿直立」，不會連「蹲夠低」也標', () => {
    const [rep] = run('lunge', synth('lunge', sequence(rest, [{ ...good, angle: 60, arm: 40 }]))).reps
    expect(outcomes(rep)).toEqual(only('lunge', 'shin_upright'))
    expect(value(rep, 'shin_upright')!).toBeGreaterThan(35)
    expect(value(rep, 'lunge_low')!).toBeLessThan(20)
  })

  it('上身前傾 32°：只標「上身不前傾」（弓箭步門檻 25°，比深蹲嚴）', () => {
    const [rep] = run('lunge', synth('lunge', sequence(rest, [{ ...good, lean: 32 }]))).reps
    expect(outcomes(rep)).toEqual(only('lunge', 'chest_up'))
  })

  it('前腿用幾何判（小腿比較直的那條），不看左右：前腳是左腳、右腳結果一樣；每隔一幀左右標籤對調也一樣', () => {
    const keys = sequence(rest, [good, { ...good, angle: 60, arm: 40 }, { ...good, angle: 115 }])
    const expected = [only('lunge'), only('lunge', 'shin_upright'), only('lunge', 'lunge_low')]
    const right = run('lunge', synth('lunge', keys, 'right')).reps
    const left = run('lunge', synth('lunge', keys, 'left')).reps
    expect(right.map(outcomes)).toEqual(expected)
    expect(left.map(outcomes)).toEqual(expected)
    const swap = (f: PoseFrame, i: number): PoseFrame => {
      if (i % 2 === 0) return f
      const p = f.p!.slice()
      for (const j of Object.keys(IDX) as Joint[]) [p[IDX[j][0]], p[IDX[j][1]]] = [p[IDX[j][1]], p[IDX[j][0]]]
      return { ...f, p }
    }
    const flipped = run('lunge', synth('lunge', keys).map(swap)).reps
    expect(flipped.map(outcomes)).toEqual(expected)
    flipped.forEach((rep, k) => {
      expect(value(rep, 'lunge_low')!).toBeCloseTo(value(right[k], 'lunge_low')!, 1)
      expect(value(rep, 'shin_upright')!).toBeCloseTo(value(right[k], 'shin_upright')!, 1)
    })
  })

  it.each(['right', 'left'] as Side[])('後腿看不到（前腳在 %s 側）：分不出前後腿，「蹲夠低」「前腿小腿」看不到、不扣分；照樣計次、判上身', (side) => {
    // 後腿是 far 那一側：visible＝right 時是左邊的點
    const far = side === 'right' ? 0 : 1
    const frames = hide(synth('lunge', sequence(rest, [good, { ...good, lean: 32 }]), side), [IDX.knee[far], IDX.ankle[far]])
    const reps = run('lunge', frames).reps
    expect(reps.map(outcomes)).toEqual([
      { lunge_low: 'unknown', chest_up: 'ok', shin_upright: 'unknown' },
      { lunge_low: 'unknown', chest_up: 'fix', shin_upright: 'unknown' },
    ])
    expect(reps[0].score).toBe(100)
  })

  /** 左右鏡像（x → 1 − x）：人改面向左邊（同後端 test_lunge.py 的 mirrored） */
  const mirror = (frames: PoseFrame[]) => frames.map((f) => ({ ...f, p: f.p!.map(([x, y, vis]): Landmark => [1 - x, y, vis]) }))

  describe('前腿小腿分前後傾：膝在踝前面是正、後面是負（ROY-785 PR5b，同後端 shin_lean_deg）', () => {
    // lungeShin（同後端的合成模型）：前腿大腿從高於水平 75° 蹲到 5°，後膝角 175° → 88°（計次那條）
    const stand: Pose = { angle: 175, lean: 5, arm: 75 }
    const low: Pose = { angle: 88, lean: 8, arm: 5 }
    const lunges = (phi: number, flip: boolean) => {
      const frames = synth('lunge', sequence(stand, [low, low]), 'right', undefined, lungeShin(phi))
      return run('lunge', flip ? mirror(frames) : frames).reps
    }

    it.each([false, true])('膝在踝後面 40°（小腿往後倒）：值是 -40°，不標「前腿小腿直立」（提示是「前膝不要往前推」，方向不對）；鏡像（面向左）：%s', (flip) => {
      const reps = lunges(-40, flip)
      expect(reps).toHaveLength(2)
      for (const rep of reps) {
        expect(outcomes(rep)).toEqual(only('lunge'))
        // 平滑（前後各 2 幀）讓最低點的值鈍一點：差 2° 以內
        expect(Math.abs(value(rep, 'shin_upright')! - -40)).toBeLessThan(2)
      }
    })

    it.each([false, true])('膝在踝前面：值和改前一樣是正的，45° 照標、10° 和 30° 不標；鏡像（面向左）：%s', (flip) => {
      for (const [phi, fix] of [[45, 'shin_upright'], [10, undefined], [30, undefined]] as const) {
        const reps = lunges(phi, flip)
        expect(reps.map(outcomes), `${phi}°`).toEqual([only('lunge', fix), only('lunge', fix)])
        for (const rep of reps) expect(Math.abs(value(rep, 'shin_upright')! - phi), `${phi}°`).toBeLessThan(2)
      }
    })

    it('兩腳踝前後分不開（水平距離不到前腿小腿長的一半）：判不出面向，「前腿小腿直立」看不到、不扣分；前腿照樣分得出來，「蹲夠低」照量', () => {
      // 前腳在左邊的點（visible left：計次看前膝，挪後腳踝不影響計次）；後腳踝（右邊的點）挪到前腳踝後面 30 px，小腿長 140 px
      const frames = synth('lunge', sequence(rest, [good]), 'left')
      const together = frames.map((f) => {
        const p = f.p!.slice()
        const [front, rear] = [p[IDX.ankle[0]], p[IDX.ankle[1]]]
        p[IDX.ankle[1]] = [front[0] - 30 / W, rear[1], rear[2]]
        return { ...f, p }
      })
      const [apart] = run('lunge', frames).reps
      const [rep] = run('lunge', together).reps
      expect(outcomes(apart)).toEqual(only('lunge'))
      expect(outcomes(rep)).toEqual({ lunge_low: 'ok', chest_up: 'ok', shin_upright: 'unknown' })
      expect(value(rep, 'shin_upright')).toBeNull()
      expect(value(rep, 'lunge_low')!).toBeCloseTo(value(apart, 'lunge_low')!, 6)
      expect(rep.score).toBe(100)
    })
  })

  describe('前腿看不清楚判看不到（ROY-785 PR5b，同後端 _front_leg_seen）', () => {
    // 第一下 0.6 秒起蹲、1.6 秒蹲到最低（髖最低）、3.1 秒站回來；這一下約 76 幀
    /** 某幾幀（照時間挑）後膝（far，左邊的點）看不到：分不出前後腿 */
    const hideRearKnee = (frames: PoseFrame[], when: (t: number) => boolean) =>
      frames.map((f) => (when(f.t) ? { ...f, p: f.p!.map((q, i): Landmark => (i === IDX.knee[0] ? [q[0], q[1], 0.1] : q)) } : f))
    const near = (a: number, b: number) => (t: number) => t >= a - 1e-9 && t <= b + 1e-9

    it('蹲低那一大段（1.0–2.3 秒，約一半的幀）看不到：超過三成，「蹲夠低」「前腿小腿直立」看不到、不扣分；照樣計次、判上身', () => {
      const [rep] = run('lunge', hideRearKnee(synth('lunge', sequence(rest, [good])), near(1.0, 2.3))).reps
      expect(outcomes(rep)).toEqual({ lunge_low: 'unknown', chest_up: 'ok', shin_upright: 'unknown' })
      expect(rep.score).toBe(100)
    })

    it('只有蹲最低那一小段（1.5–1.7 秒，7 幀）看不到：不到三成，但髖最低那幀前後 2 幀都分不出前腿，判看不到（改前從旁邊的幀挑最低點，大腿量得偏大、誤標「蹲夠低」）', () => {
      // 蹲到膝角 96°：最低點前腿大腿約 16°（沒超過 20°）
      const deep: Pose = { ...good, angle: 96 }
      const [seen] = run('lunge', synth('lunge', sequence(rest, [deep]))).reps
      expect(outcomes(seen)).toEqual(only('lunge'))
      expect(value(seen, 'lunge_low')!).toBeLessThan(20)
      const [rep] = run('lunge', hideRearKnee(synth('lunge', sequence(rest, [deep])), near(1.5, 1.7))).reps
      expect(outcomes(rep)).toEqual({ lunge_low: 'unknown', chest_up: 'ok', shin_upright: 'unknown' })
      expect(value(rep, 'lunge_low')).toBeNull()
    })

    it.each([
      ['蹲下途中一小段（1.1–1.3 秒）', near(1.1, 1.3)],
      ['最低點那 2 幀（1.6–1.633 秒）：前後 2 幀內還有看得到的', near(1.6, 1.64)],
    ])('只閃一下看不到（%s）：照量，和沒遮的差不到 1°', (_, when) => {
      const [full] = run('lunge', synth('lunge', sequence(rest, [good]))).reps
      const [rep] = run('lunge', hideRearKnee(synth('lunge', sequence(rest, [good])), when)).reps
      expect(outcomes(rep)).toEqual(only('lunge'))
      expect(Math.abs(value(rep, 'lunge_low')! - value(full, 'lunge_low')!)).toBeLessThan(1)
      expect(Math.abs(value(rep, 'shin_upright')! - value(full, 'shin_upright')!)).toBeLessThan(1)
    })
  })
})
