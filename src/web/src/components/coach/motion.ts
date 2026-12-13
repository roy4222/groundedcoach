/**
 * Coach G 的動作（純函式，不碰 DOM）：每一幀從狀態算出各部位的位置和表情，CoachG.tsx 再把它套到 SVG 上。
 * 動作照 gc-coach 的 coach-avatar-B-v3 原型（ROY-783 定案）：
 * - 待機：上下浮動、輕晃、隨機眨眼（2.2–5.2 秒一次，兩成機會馬上再眨一次）。
 * - 眼神：有目標就看著它；沒有就每 0.7–2.9 秒換個地方看（東張西望）。
 * - poke（點一下）：嚇一跳，眼睛放大。
 * - react good：跳起來、彎月眼、臉紅 1.3 秒；react bad：搖頭、皺眉 1.5 秒。
 * - 平常的 mood：idle 或 sleepy（半瞇眼，休息倒數時）。
 * - reduced（系統設定減少動態效果）：不浮動、不跳、不搖，只留表情和眼神。
 */
export type Mood = 'idle' | 'sleepy' | 'happy' | 'stern'
export type BaseMood = 'idle' | 'sleepy'

export type MotionState = {
  /** 眼神現在的位置與目標（-1..1，x 往右、y 往下） */
  gx: number
  gy: number
  tx: number
  ty: number
  blink: number
  nextBlink: number
  nextLook: number
  hop: number
  shake: number
  surp: number
  mood: Mood
  moodUntil: number
}

/** 一幀的姿勢：CoachG.tsx 照這個改 SVG 的 transform 和 opacity。 */
export type Pose = {
  body: { x: number; y: number; rot: number; sx: number; sy: number }
  shadow: { rx: number; opacity: number }
  face: { x: number; y: number }
  logo: { x: number; sx: number }
  band: { y: number }
  tails: [number, number]
  /** 兩隻眼睛的中心 x、縮放、瞳孔位移、顯示哪一種眼睛 */
  eyes: { x: [number, number]; sx: number; sy: number; pupil: { x: number; y: number }; open: boolean; happy: boolean; lid: boolean }
  blush: number
  mood: Mood
}

export type StepInput = {
  /** performance.now()（毫秒） */
  now: number
  /** 開始後經過的秒數（浮動、尾巴擺動用） */
  t: number
  /** 這一幀相當於幾個 60 fps 的幀（掉幀時衰減一樣快） */
  k: number
  /** 眼睛要看的方向（-1..1）；null＝東張西望 */
  target: { x: number; y: number } | null
  base: BaseMood
  reduced: boolean
  rand?: () => number
}

export function initialMotion(): MotionState {
  return { gx: 0, gy: 0, tx: 0, ty: 0, blink: 0, nextBlink: 1500, nextLook: 0, hop: 0, shake: 0, surp: 0, mood: 'idle', moodUntil: 0 }
}

/** 做對 good：跳起來＋彎月眼＋臉紅；做錯 bad：搖頭＋皺眉。 */
export function react(s: MotionState, kind: 'good' | 'bad', now: number): void {
  if (kind === 'good') {
    s.mood = 'happy'
    s.moodUntil = now + 1300
    s.hop = 1
  } else {
    s.mood = 'stern'
    s.moodUntil = now + 1500
    s.shake = 1
  }
}

/** 點一下：嚇一跳。 */
export function poke(s: MotionState): void {
  s.surp = 1
}

const clamp = (v: number) => Math.max(-1, Math.min(1, v))

/** 往前走一幀（會改 s），回這一幀的姿勢。 */
export function step(s: MotionState, i: StepInput): Pose {
  const rand = i.rand ?? Math.random
  const { now, t, k, reduced } = i
  if (i.target) {
    s.tx = clamp(i.target.x)
    s.ty = clamp(i.target.y)
  } else if (now > s.nextLook) {
    const r = rand()
    s.tx = r < 0.25 ? 0 : rand() * 2 - 1
    s.ty = r < 0.25 ? 0 : rand() * 1.4 - 0.7
    s.nextLook = now + 700 + rand() * 2200
  }
  if (now > s.nextBlink) {
    s.blink = 1
    s.nextBlink = now + (rand() < 0.2 ? 220 : 2200 + rand() * 3000)
  }
  if (now > s.moodUntil) s.mood = i.base
  const ease = Math.min(1, (i.target ? 0.18 : 0.07) * k)
  s.gx += (s.tx - s.gx) * ease
  s.gy += (s.ty - s.gy) * ease
  s.blink = Math.max(0, s.blink - 0.12 * k)
  s.surp = Math.max(0, s.surp - 0.02 * k)
  s.hop = Math.max(0, s.hop - 0.025 * k)
  s.shake = Math.max(0, s.shake - 0.03 * k)

  const bob = reduced ? 0 : Math.sin(t * 2) * 4
  const hopY = reduced ? 0 : -Math.sin(s.hop * Math.PI) * 30
  const wob = reduced ? 0 : Math.sin(s.shake * 30) * s.shake
  const sq = !reduced && s.hop > 0 ? 1 + Math.sin(s.hop * Math.PI * 2) * 0.06 : 1
  const lift = bob + hopY
  const open = s.mood === 'sleepy' ? 0.35 : 1
  const surp = 1 + s.surp * 0.3
  const blinkS = 1 - Math.sin(Math.min(1, s.blink) * Math.PI) * 0.95
  return {
    body: { x: wob * 10, y: lift, rot: wob * 6 + s.gx * 4 + (reduced ? 0 : Math.sin(t * 1.3) * 1.5), sx: sq, sy: 2 - sq },
    shadow: { rx: 58 + lift * 0.6, opacity: 0.18 + lift * 0.002 },
    face: { x: s.gx * 20, y: s.gy * 10 },
    logo: { x: 100 + s.gx * 30, sx: Math.cos(s.gx * 1.1) },
    band: { y: s.gy * 5 },
    tails: [(reduced ? 0 : Math.sin(t * 5) * 8) - s.gx * 10, (reduced ? 0 : Math.sin(t * 5 + 1.3) * 10) - s.gx * 10],
    eyes: {
      x: [82 - s.gx * 2, 118 + s.gx * 2],
      sx: surp,
      sy: Math.max(0.06, blinkS * open * surp),
      pupil: { x: s.gx * 6, y: (s.gy * 9 + (s.mood === 'sleepy' ? 6 : 0)) * 0.6 },
      open: s.mood !== 'happy',
      happy: s.mood === 'happy',
      lid: s.mood === 'stern',
    },
    blush: s.mood === 'happy' ? 0.7 : 0,
    mood: s.mood,
  }
}
