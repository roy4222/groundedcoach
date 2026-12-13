import { describe, expect, it } from 'vitest'
import { initialMotion, poke, react, step, type BaseMood, type MotionState, type StepInput } from './motion'

/** 照 60 fps 跑 ms 毫秒，回最後一幀的姿勢；眨眼排到很後面，不影響眼睛高度。 */
function run(s: MotionState, ms: number, o: Partial<StepInput> & { start?: number } = {}) {
  const start = o.start ?? 10_000
  s.nextBlink = Infinity
  let pose = step(s, { now: start, t: start / 1000, k: 1, target: null, base: 'idle', reduced: false, rand: () => 0.5, ...o })
  for (let now = start + 16.7; now <= start + ms; now += 16.7) pose = step(s, { now, t: now / 1000, k: 1, target: null, base: 'idle', reduced: false, rand: () => 0.5, ...o })
  return pose
}
const fresh = () => initialMotion()

describe('Coach G 的動作（motion.ts）', () => {
  it('mood：平常眼睛全開；sleepy（休息時）半瞇眼', () => {
    expect(run(fresh(), 200).eyes.sy).toBeCloseTo(1, 5)
    const sleepy = run(fresh(), 200, { base: 'sleepy' as BaseMood })
    expect(sleepy.eyes.sy).toBeCloseTo(0.35, 5)
    expect(sleepy.mood).toBe('sleepy')
  })

  it('待機會上下浮動（不同時間的高度不一樣）', () => {
    const ys = [0, 400, 800].map((ms) => run(fresh(), ms).body.y)
    expect(new Set(ys.map((y) => y.toFixed(2))).size).toBeGreaterThan(1)
  })

  it('reaction good：跳起來、彎月眼、臉紅；1.3 秒後回到平常', () => {
    const s = fresh()
    run(s, 100)
    react(s, 'good', 10_100)
    const mid = run(s, 330, { start: 10_116.7 })
    expect(mid.mood).toBe('happy')
    expect(mid.eyes.happy).toBe(true)
    expect(mid.eyes.open).toBe(false)
    expect(mid.blush).toBeGreaterThan(0)
    expect(mid.body.y, '往上跳（y 是負的）').toBeLessThan(-10)
    const after = run(s, 1500, { start: 10_116.7 })
    expect(after.mood).toBe('idle')
    expect(after.eyes.happy).toBe(false)
  })

  it('reaction bad：搖頭（左右位移）、皺眉（眼皮蓋下來）', () => {
    const s = fresh()
    react(s, 'bad', 10_000)
    const p = run(s, 50)
    expect(p.mood).toBe('stern')
    expect(p.eyes.lid).toBe(true)
    expect(Math.abs(p.body.x)).toBeGreaterThan(0.5)
  })

  it('點一下（poke）：嚇一跳，眼睛放大', () => {
    const s = fresh()
    poke(s)
    expect(run(s, 0).eyes.sx).toBeGreaterThan(1.2)
  })

  it('reduced-motion：不浮動、做對也不跳、做錯也不搖，表情照樣有', () => {
    const s = fresh()
    for (const ms of [0, 400, 800]) expect(run(fresh(), ms, { reduced: true }).body.y).toBe(0)
    react(s, 'good', 10_000)
    const happy = run(s, 330, { reduced: true })
    expect(happy.body.y).toBe(0)
    expect(happy.eyes.happy).toBe(true)
    const t = fresh()
    react(t, 'bad', 10_000)
    const stern = run(t, 50, { reduced: true })
    expect(stern.body.x).toBe(0)
    expect(stern.eyes.lid).toBe(true)
  })

  it('有目標就看著它（眼神往目標靠）；沒有目標就自己換地方看', () => {
    const right = run(fresh(), 600, { target: { x: 1, y: 0 } })
    expect(right.face.x).toBeGreaterThan(15)
    const s = fresh()
    const around = run(s, 600, { rand: () => 0.9 })
    expect(Math.abs(around.face.x)).toBeGreaterThan(1)
  })
})
