/// <reference types="node" />
// ROY-641 步驟 2：啞鈴划船（單手）、側平舉的動作檔。要讀 repo 根目錄的動作檔與後端規則檔，需要 Node 的型別。
import { Line3, Vector2, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import {
  angle,
  demoFrames,
  errorFrames,
  type Frame,
  front,
  range,
  readMotion,
  readRules,
  ruleOf,
  side,
  torsoLength,
  trunkTilt,
  violates,
} from './figure-measures.test-helpers';
import { checkErrorRules, MAX_MOTION_BYTES, MotionFormatError } from './motion-format';
import { footContacts } from './planting';
import { createRig, setProp } from './rig';
import { sample, sampleError } from './sampler';

const row = readMotion('bent_over_row');
const raise = readMotion('lateral_raise');

describe('步驟 2 的動作檔格式', () => {
  it.each([row, raise])('$motion.id：通過格式檢查、小於 5120 位元組、每個錯誤版都有標紅', ({ text, motion }) => {
    expect(Buffer.byteLength(text)).toBeLessThan(MAX_MOTION_BYTES);
    expect(motion.errors.length).toBeGreaterThan(0);
    for (const error of motion.errors) expect(error.highlight.length).toBeGreaterThan(0);
  });
});

describe('錯誤版的 rule_id 對到 A 區塊的規則檔（先紅後綠）', () => {
  it.each([
    { id: 'bent_over_row', ticket: 'ROY-614', motion: row.motion },
    { id: 'lateral_raise', ticket: 'ROY-615', motion: raise.motion },
  ])('$id：每個 rule_id 都在 $ticket 的 rules.json；換成不存在的 id 會被擋', ({ id, ticket, motion }) => {
    const ruleIds = readRules(id, ticket).form_checks.map((rule) => rule.id);
    for (const error of motion.errors) expect(ruleIds, error.id).toContain(error.rule_id);
    expect(() => checkErrorRules(motion, ruleIds)).not.toThrow();

    const fake = structuredClone(motion);
    fake.errors[0].rule_id = 'no_such_rule_for_test';
    expect(() => checkErrorRules(fake, ruleIds)).toThrow(MotionFormatError);
    expect(() => checkErrorRules(fake, ruleIds)).toThrow(/no_such_rule_for_test/);
  });
});

/** 拉的那隻手（動作檔 prop.hands）。 */
const PULL = 'left' as const;
const sinDeg = (d: number) => Math.sin((d * Math.PI) / 180);

/**
 * 手肘高出軀幹線多少（側面，以這側軀幹長為單位），跟後端 bent_over_row/features.py elbow_lift 一樣：
 * 正＝在背的那一側。軀幹對垂直不到 20 度時分不出上下，回 null。
 */
function elbowLift(f: Frame, s: 'left' | 'right'): number | null {
  const shoulder = side(f.p[`${s}_shoulder`]);
  const torso = shoulder.clone().sub(side(f.p[`${s}_hip`]));
  const length = torso.length();
  const u = torso.clone().divideScalar(length);
  if (Math.abs(u.x) < sinDeg(20)) return null;
  // 人偶座標的 y 朝上，所以取 y 分量為正的那個法向量（後端影像座標 y 朝下，取朝上的）。
  let normal = new Vector2(u.y, -u.x);
  if (normal.y < 0) normal = normal.negate();
  return side(f.p[`${s}_elbow`]).sub(shoulder).dot(normal) / length;
}
const rowElbow = (f: Frame) => angle(f.p[`${PULL}_shoulder`], f.p[`${PULL}_elbow`], f.p[`${PULL}_wrist`], side);
const median = (values: number[]) => {
  const sorted = [...values].sort((a, b) => a - b);
  const m = sorted.length / 2;
  return sorted.length % 2 ? sorted[Math.floor(m)] : (sorted[m - 1] + sorted[m]) / 2;
};

describe('單手啞鈴划船', () => {
  const { motion } = row;
  const rules = () => readRules('bent_over_row', 'ROY-614');
  const demo = demoFrames(motion);
  const upright = errorFrames(motion, motion.errors[0]);

  it('上身太直（torso_upright）：示範版軀幹中位數傾斜到門檻以上，錯誤版不到', () => {
    const rule = ruleOf(rules(), 'torso_upright');
    expect(rule.feature).toBe('trunk_tilt_median');
    const demoTilt = median(demo.map((f) => trunkTilt(f.p)));
    const errorTilt = median(upright.map((f) => trunkTilt(f.p)));
    expect(demoTilt).toBeGreaterThan(60);
    expect(violates(rule, demoTilt)).toBe(false);
    expect(violates(rule, errorTilt)).toBe(true);
  });

  it('示範版不觸發身體擺動（trunk_swing）、拉不夠高（short_pull）：軀幹不動，手肘拉到比背高', () => {
    const r = rules();
    const swing = range(demo.map((f) => trunkTilt(f.p)));
    expect(violates(ruleOf(r, 'trunk_swing'), swing)).toBe(false);
    const lifts = demo.map((f) => elbowLift(f, PULL)).filter((v): v is number => v !== null);
    expect(lifts.length).toBe(demo.length);
    expect(Math.max(...lifts)).toBeGreaterThan(0.1);
    expect(violates(ruleOf(r, 'short_pull'), Math.max(...lifts))).toBe(false);
  });

  it('數得到一下：拉的那隻手肘角（側面）最小低於 enter、最大高於 exit，示範版和錯誤版都是', () => {
    const { counter } = rules();
    expect(counter.feature).toBe('elbow_angle');
    for (const frames of [demo, upright]) {
      const elbows = frames.map(rowElbow);
      expect(Math.min(...elbows)).toBeLessThan(counter.enter_threshold);
      expect(Math.max(...elbows)).toBeGreaterThan(counter.exit_threshold);
    }
  });

  it('兩個版本都腳貼地：兩隻腳的腳底都在 y = 0、腳掌平踩、腳踝不滑', () => {
    for (const f of [...demo, ...upright]) {
      for (const foot of footContacts(f.rig)) {
        expect(foot.sole, `${foot.side}，進度 ${f.phase}`).toBeCloseTo(0, 6);
        expect(Math.abs(foot.toe.y)).toBeLessThan(1e-6);
        expect(foot.ankle.z).toBeCloseTo(0, 6);
      }
    }
  });

  it('只有左手拿啞鈴（prop.hands left）；右手撐在右大腿上（ACE 是撐在板凳上，人偶沒畫板凳）', () => {
    const rig = createRig();
    setProp(rig, motion.prop);
    expect(rig.props.left.every((o) => o.visible)).toBe(true);
    expect(rig.props.right.some((o) => o.visible)).toBe(false);
    for (const f of [...demo, ...upright]) {
      const hand = f.rig.joints.right_wrist.localToWorld(new Vector3(0, -0.05, 0));
      const thigh = new Line3(f.p.right_hip, f.p.right_knee);
      const touching = thigh.closestPointToPoint(hand, true, new Vector3()).distanceTo(hand);
      // 手掌半徑 0.075＋大腿半徑 0.072：貼著、不穿進去也不懸空。
      expect(touching, `進度 ${f.phase}`).toBeGreaterThan(0.12);
      expect(touching, `進度 ${f.phase}`).toBeLessThan(0.2);
    }
  });

  it('不是只換顏色：錯誤版的骨盆（彎腰角度）不一樣，標紅的是軀幹', () => {
    const error = motion.errors[0];
    expect(error.highlight).toEqual(['spine']);
    const a = sample(motion, 0.5);
    const b = sampleError(motion, error, 0.5);
    expect(b.pelvis.angleTo(a.pelvis)).toBeGreaterThan(0.6);
  });
});

/** 手臂抬多高（正面）：肩→腕跟「正下方」的夾角，0 是垂在身側、90 是跟肩膀同高、180 是舉到頭頂。 */
function armElevation(f: Frame, s: 'left' | 'right'): number {
  const arm = front(f.p[`${s}_wrist`]).sub(front(f.p[`${s}_shoulder`]));
  return (new Vector2(0, -1).angleTo(arm) * 180) / Math.PI;
}
/** 掌心朝哪裡（人偶座標）：手腕座標的 +z（站姿時掌心朝前）。 */
const palm = (f: Frame, s: 'left' | 'right') => new Vector3(0, 0, 1).transformDirection(f.rig.joints[`${s}_wrist`].matrixWorld);

describe('側平舉', () => {
  const { motion } = raise;
  const demo = demoFrames(motion);
  const tooHigh = errorFrames(motion, motion.errors[0]);
  const topOf = (frames: Frame[]) => frames[frames.length / 2];

  it('示範版舉到跟肩膀同高、不超過（ACE：arms level with your shoulders）；錯誤版舉過肩，手腕比肩高', () => {
    for (const s of ['left', 'right'] as const) {
      expect(Math.max(...demo.map((f) => armElevation(f, s)))).toBeGreaterThan(80);
      expect(Math.max(...demo.map((f) => armElevation(f, s)))).toBeLessThan(100);
      expect(Math.max(...tooHigh.map((f) => armElevation(f, s)))).toBeGreaterThan(115);
      const top = topOf(tooHigh);
      expect(top.p[`${s}_wrist`].y - top.p[`${s}_shoulder`].y).toBeGreaterThan(0.3);
    }
  });

  /** 手肘比肩膀高多少（正面，軀幹長為單位），跟 ROY-615 lateral_raise/features.py 的 elbow_height 一樣。 */
  const elbowHeight = (f: Frame, s: 'left' | 'right') => (f.p[`${s}_elbow`].y - f.p[`${s}_shoulder`].y) / torsoLength(f.p);
  const rules = () => readRules('lateral_raise', 'ROY-615');

  it('舉過肩（raise_too_high）：示範版最高時手肘高度不到門檻，錯誤版超過', () => {
    const rule = ruleOf(rules(), 'raise_too_high');
    expect(rule.feature).toBe('max_elbow_height');
    const maxOf = (frames: Frame[]) => Math.max(...frames.flatMap((f) => [elbowHeight(f, 'left'), elbowHeight(f, 'right')]));
    expect(violates(rule, maxOf(demo))).toBe(false);
    expect(violates(rule, maxOf(tooHigh))).toBe(true);
  });

  it('兩個版本都數得到一下（先上後下）：手肘高度最大高於 enter、最小低於 exit', () => {
    const { counter } = rules();
    expect(counter).toMatchObject({ feature: 'elbow_height', direction: 'up_then_down' });
    for (const frames of [demo, tooHigh]) {
      const heights = frames.map((f) => elbowHeight(f, 'left'));
      expect(Math.max(...heights)).toBeGreaterThan(counter.enter_threshold);
      expect(Math.min(...heights)).toBeLessThan(counter.exit_threshold);
    }
  });

  it('示範版不觸發手肘角度一直變（elbow_bend_changes，正面 2D 肘角）與借力（momentum，軀幹不動）', () => {
    const r = rules();
    for (const s of ['left', 'right'] as const) {
      const elbows = demo.map((f) => angle(f.p[`${s}_shoulder`], f.p[`${s}_elbow`], f.p[`${s}_wrist`], front));
      expect(violates(ruleOf(r, 'elbow_bend_changes'), range(elbows))).toBe(false);
    }
    expect(violates(ruleOf(r, 'momentum'), range(demo.map((f) => trunkTilt(f.p))))).toBe(false);
  });

  it('手肘微彎、整下角度不變（立體肘角 150–178°，變動小於 3°；微彎朝前，正面看不出來）', () => {
    const elbow3d = (f: Frame, s: 'left' | 'right') =>
      (f.p[`${s}_shoulder`].clone().sub(f.p[`${s}_elbow`]).angleTo(f.p[`${s}_wrist`].clone().sub(f.p[`${s}_elbow`])) * 180) / Math.PI;
    for (const s of ['left', 'right'] as const) {
      const elbows = demo.map((f) => elbow3d(f, s));
      expect(Math.min(...elbows)).toBeGreaterThan(150);
      expect(Math.max(...elbows)).toBeLessThan(178);
      expect(range(elbows)).toBeLessThan(3);
    }
  });

  it('ACE 的握法：一開始掌心朝身體（neutral），舉到頂掌心朝下；兩手都拿啞鈴', () => {
    const [start, top] = [demo[0], topOf(demo)];
    expect(palm(start, 'left').x).toBeLessThan(-0.95);
    expect(palm(start, 'right').x).toBeGreaterThan(0.95);
    expect(palm(top, 'left').y).toBeLessThan(-0.95);
    expect(palm(top, 'right').y).toBeLessThan(-0.95);
    const rig = createRig();
    setProp(rig, motion.prop);
    expect([...rig.props.left, ...rig.props.right].every((o) => o.visible)).toBe(true);
  });

  it('不是只換顏色：錯誤版只有肩膀不一樣，標紅的是兩隻上臂', () => {
    const error = motion.errors[0];
    expect(error.highlight).toEqual(['left_shoulder', 'right_shoulder']);
    const a = sample(motion, 0.5);
    const b = sampleError(motion, error, 0.5);
    expect(b.left_shoulder.angleTo(a.left_shoulder)).toBeGreaterThan(0.6);
    expect(b.left_elbow.angleTo(a.left_elbow)).toBeLessThan(1e-6);
  });
});
