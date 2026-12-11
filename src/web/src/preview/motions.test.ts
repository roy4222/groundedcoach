/// <reference types="node" />
// ROY-641 步驟 1：高腳杯深蹲、啞鈴肩推的動作檔。要讀 repo 根目錄的動作檔與後端規則檔，需要 Node 的型別。
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import {
  angle,
  demoFrames,
  errorFrames,
  type Frame,
  front,
  hipMid,
  leanFromVertical,
  readMotion,
  readRules,
  REPO,
  ruleOf,
  shoulderMid,
  side,
  torsoLength,
  trunkTilt,
  violates,
} from './figure-measures.test-helpers';
import { checkErrorRules, MAX_MOTION_BYTES, MotionFormatError, parseMotion } from './motion-format';
import { footContacts } from './planting';
import { createRig, GOBLET_CENTER, REST_OFFSET, setProp } from './rig';
import { sample, sampleError, toQuaternion } from './sampler';
import { applyPose } from './pose';

const squat = readMotion('goblet_squat');
const press = readMotion('shoulder_press');

describe('步驟 1 的動作檔格式', () => {
  it.each([squat, press])('$motion.id：通過格式檢查、小於 5120 位元組、每個錯誤版都有標紅', ({ text, motion }) => {
    expect(Buffer.byteLength(text)).toBeLessThan(MAX_MOTION_BYTES);
    expect(motion.errors.length).toBeGreaterThan(0);
    for (const error of motion.errors) expect(error.highlight.length).toBeGreaterThan(0);
  });

  it('高腳杯拿法：grip goblet 只能配 hands both（一個啞鈴雙手捧）', () => {
    const bad = JSON.parse(squat.text);
    bad.prop.hands = 'left';
    expect(() => parseMotion(JSON.stringify(bad))).toThrow(/hands/);
  });
});

describe('錯誤版的 rule_id 對到 A 區塊的規則檔（先紅後綠）', () => {
  it.each([
    { id: 'goblet_squat', ticket: 'ROY-612', motion: squat.motion },
    { id: 'shoulder_press', ticket: 'ROY-613', motion: press.motion },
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

/** 大腿（髖→膝）高於水平幾度（側面），跟後端 goblet_squat/features.py thigh_angle_deg 一樣：平行 0、髖低於膝是負的。 */
function thighAngle(f: Frame, s: 'left' | 'right'): number {
  const d = side(f.p[`${s}_knee`]).sub(side(f.p[`${s}_hip`]));
  return (Math.atan2(-d.y, Math.abs(d.x)) * 180) / Math.PI;
}
const kneeAngle = (f: Frame, s: 'left' | 'right') => angle(f.p[`${s}_hip`], f.p[`${s}_knee`], f.p[`${s}_ankle`], side);

describe('高腳杯深蹲：腳貼地', () => {
  const { motion } = squat;
  const cases = [
    { name: '示範版', frames: demoFrames(motion) },
    { name: '錯誤版', frames: errorFrames(motion, motion.errors[0]) },
  ];

  it.each(cases)('$name：整個循環兩隻腳的腳底都在 y = 0、腳掌平踩、腳踝不前後左右滑', ({ frames }) => {
    for (const f of frames) {
      for (const foot of footContacts(f.rig)) {
        expect(foot.sole, `${foot.side} 腳底，進度 ${f.phase}`).toBeCloseTo(0, 6);
        expect(Math.abs(foot.toe.y), `${foot.side} 腳掌平，進度 ${f.phase}`).toBeLessThan(1e-6);
        expect(foot.ankle.z, `${foot.side} 腳踝前後，進度 ${f.phase}`).toBeCloseTo(0, 6);
        expect(Math.abs(foot.ankle.x), `${foot.side} 腳踝左右，進度 ${f.phase}`).toBeCloseTo(0.11, 6);
      }
    }
  });

  it('骨盆側傾（pelvis 繞 z 轉）時，著地那隻腳也不左右滑，回到站姿的位置', () => {
    const rig = createRig();
    applyPose(rig, { pelvis: toQuaternion([0, 0, 10]) });
    const planted = footContacts(rig).reduce((a, b) => (b.sole < a.sole ? b : a));
    expect(planted.sole).toBeCloseTo(0, 6);
    expect(planted.ankle.x).toBeCloseTo(planted.side === 'left' ? 0.11 : -0.11, 6);
    expect(planted.ankle.z).toBeCloseTo(0, 6);
  });

  it('先紅後綠：同一個蹲到底的姿勢不貼地（骨盆留在站姿高度）時，腳底離地超過 0.3', () => {
    const rig = createRig();
    applyPose(rig, sample(motion, 0.5));
    rig.joints.pelvis.position.copy(REST_OFFSET.pelvis);
    for (const foot of footContacts(rig)) expect(foot.sole).toBeGreaterThan(0.3);
  });

  it('骨盆往下、往後（蹲下去的樣子），站起來回到原位', () => {
    const [top, bottom] = [demoFrames(motion, 2)[0], demoFrames(motion, 2)[1]];
    expect(top.p.pelvis.y).toBeCloseTo(REST_OFFSET.pelvis.y, 6);
    expect(top.p.pelvis.y - bottom.p.pelvis.y).toBeGreaterThan(0.4);
    expect(bottom.p.pelvis.z).toBeLessThan(-0.1);
  });
});

describe('高腳杯深蹲：姿勢對到規則', () => {
  const { motion } = squat;
  const rules = () => readRules('goblet_squat', 'ROY-612');
  const demo = demoFrames(motion);
  const shallow = errorFrames(motion, motion.errors[0]);
  const minThigh = (frames: Frame[]) => Math.min(...frames.flatMap((f) => [thighAngle(f, 'left'), thighAngle(f, 'right')]));

  it('深度不足（depth_shallow）：示範版蹲到髖低於膝（ACE）、不觸發；錯誤版最低時大腿仍高於門檻', () => {
    const rule = ruleOf(rules(), 'depth_shallow');
    expect(rule.feature).toBe('min_thigh_angle');
    expect(minThigh(demo)).toBeLessThan(0);
    expect(violates(rule, minThigh(demo))).toBe(false);
    expect(violates(rule, minThigh(shallow))).toBe(true);
  });

  it('兩個版本都數得到一下：膝角最小低於 enter、最大高於 exit（錯誤版也要先被數到，才會被判）', () => {
    const { counter } = rules();
    expect(counter.feature).toBe('knee_angle');
    for (const frames of [demo, shallow]) {
      const knees = frames.map((f) => kneeAngle(f, 'left'));
      expect(Math.min(...knees)).toBeLessThan(counter.enter_threshold);
      expect(Math.max(...knees)).toBeGreaterThan(counter.exit_threshold);
    }
  });

  it('示範版不觸發上身前傾（trunk_lean）：整個循環軀幹傾斜小於門檻', () => {
    const rule = ruleOf(rules(), 'trunk_lean');
    const maxTilt = Math.max(...demo.map((f) => trunkTilt(f.p)));
    expect(maxTilt).toBeGreaterThan(10);
    expect(violates(rule, maxTilt)).toBe(false);
  });

  it('不是只換顏色：錯誤版只改腿（覆寫表列的關節），手和軀幹跟示範版一樣', () => {
    const error = motion.errors[0];
    for (const phase of [0.25, 0.5]) {
      const a = sample(motion, phase);
      const b = sampleError(motion, error, phase);
      expect(b.left_hip.angleTo(a.left_hip)).toBeGreaterThan(0.3);
      for (const joint of ['spine', 'left_shoulder', 'right_elbow'] as const) expect(b[joint].angleTo(a[joint])).toBeLessThan(1e-6);
    }
  });
});

describe('高腳杯深蹲：雙手在胸前捧一個啞鈴', () => {
  it('手上啞鈴的名稱跟 ROY-661 一樣，描邊殼跟著同名（左邊 x 負的那片叫 negx）', () => {
    const rig = createRig();
    for (const s of ['left', 'right'] as const) {
      const names = rig.props[s].map((o) => o.name).sort();
      expect(names).toEqual([`${s}_dumbbell_handle`, `${s}_dumbbell_plate_negx`, `${s}_dumbbell_plate_posx`]);
      for (const mesh of rig.props[s]) {
        expect(mesh.children.map((c) => c.name)).toEqual([`${mesh.name}_outline`]);
        if (mesh.name.endsWith('_negx')) expect(mesh.position.x).toBeLessThan(0);
        if (mesh.name.endsWith('_posx')) expect(mesh.position.x).toBeGreaterThan(0);
      }
    }
  });

  it('setProp：goblet 只顯示胸前的啞鈴，手上的藏起來；換回 both 又是兩手各一個', () => {
    const rig = createRig();
    setProp(rig, squat.motion.prop);
    expect(rig.props.goblet.every((o) => o.visible)).toBe(true);
    expect([...rig.props.left, ...rig.props.right].some((o) => o.visible)).toBe(false);
    setProp(rig, { kind: 'dumbbell', hands: 'both', grip: 'supinated' });
    expect(rig.props.goblet.some((o) => o.visible)).toBe(false);
    expect([...rig.props.left, ...rig.props.right].every((o) => o.visible)).toBe(true);
  });

  it('整個循環兩隻手都貼著啞鈴上端（手心到啞鈴中心的距離小於 0.15）、兩手肘在胸前', () => {
    for (const f of demoFrames(squat.motion, 8)) {
      const dumbbell = f.rig.joints.chest.localToWorld(GOBLET_CENTER.clone());
      for (const s of ['left', 'right'] as const) {
        const hand = f.rig.joints[`${s}_wrist`].localToWorld(new Vector3(0, -0.05, 0));
        expect(hand.distanceTo(dumbbell), `${s} 手，進度 ${f.phase}`).toBeLessThan(0.15);
      }
    }
  });
});

describe('啞鈴肩推：先上後下、姿勢對到規則', () => {
  const { motion } = press;
  const rules = () => readRules('shoulder_press', 'ROY-613');
  const demo = demoFrames(motion);
  const leaning = errorFrames(motion, motion.errors[0]);
  const elbow = (f: Frame, s: 'left' | 'right') => angle(f.p[`${s}_shoulder`], f.p[`${s}_elbow`], f.p[`${s}_wrist`], front);
  /** 往後仰幾度（側面，人偶面向 +z：肩在髖後面＝往後），跟後端 lean_back_max_deg 一樣往前是負的。 */
  const leanBack = (f: Frame) => -leanFromVertical(hipMid(f.p), shoulderMid(f.p));

  it('先上後下：進度 0 手肘彎著（啞鈴在肩膀高度），到 0.5 一路伸直，再回來', () => {
    const elbows = demo.map((f) => elbow(f, 'left'));
    const top = demo.length / 2;
    for (let i = 1; i <= top; i++) expect(elbows[i], `進度 ${demo[i].phase}`).toBeGreaterThan(elbows[i - 1]);
    for (let i = top + 1; i < demo.length; i++) expect(elbows[i], `進度 ${demo[i].phase}`).toBeLessThan(elbows[i - 1]);
    const wristOverShoulder = demo[0].p.left_wrist.y - demo[0].p.left_shoulder.y;
    expect(wristOverShoulder).toBeGreaterThan(0.15);
    expect(wristOverShoulder).toBeLessThan(0.45);
  });

  it('數得到一下：肘角（正面）最小低於 exit、最大高於 enter；示範版推到頂伸直，不觸發沒推直（no_lockout）', () => {
    const r = rules();
    expect(r.counter).toMatchObject({ feature: 'elbow_angle', direction: 'up_then_down' });
    for (const s of ['left', 'right'] as const) {
      const elbows = demo.map((f) => elbow(f, s));
      expect(Math.min(...elbows)).toBeLessThan(r.counter.exit_threshold);
      expect(Math.max(...elbows)).toBeGreaterThan(r.counter.enter_threshold);
      expect(violates(ruleOf(r, 'no_lockout'), Math.max(...elbows))).toBe(false);
    }
  });

  it('身體後仰（lean_back）：錯誤版往後仰超過門檻，示範版幾乎不動', () => {
    const rule = ruleOf(rules(), 'lean_back');
    expect(rule.feature).toBe('lean_back_max_deg');
    const demoMax = Math.max(...demo.map(leanBack));
    const errorMax = Math.max(...leaning.map(leanBack));
    expect(Math.abs(demoMax)).toBeLessThan(1);
    expect(violates(rule, demoMax)).toBe(false);
    expect(violates(rule, errorMax)).toBe(true);
  });

  it('示範版也不觸發左右不平（uneven_arms）、推到頂往前飄（drift_forward）', () => {
    const r = rules();
    const levelDiff = Math.max(...demo.map((f) => Math.abs(f.p.left_wrist.y - f.p.right_wrist.y) / torsoLength(f.p)));
    expect(violates(ruleOf(r, 'uneven_arms'), levelDiff)).toBe(false);
    const top = demo[demo.length / 2];
    const drift = leanFromVertical(top.p.left_shoulder, top.p.left_wrist);
    expect(violates(ruleOf(r, 'drift_forward'), drift)).toBe(false);
  });

  it('不是只換顏色：錯誤版只有軀幹不一樣，標紅的是軀幹（spine）', () => {
    const error = motion.errors[0];
    expect(error.highlight).toEqual(['spine']);
    const a = sample(motion, 0.5);
    const b = sampleError(motion, error, 0.5);
    expect(b.spine.angleTo(a.spine)).toBeGreaterThan(0.4);
    expect(b.left_shoulder.angleTo(a.left_shoulder)).toBeLessThan(1e-6);
  });
});

describe('動作目錄的 motion_id 指到這裡的動作檔', () => {
  const exercises = new URL('src/groundedcoach/exercises/', REPO);
  /** 後端每個動作的 catalog.json（C1c）裡的 motion_id；沒有 catalog.json 的資料夾跳過。 */
  const catalogMotionIds = () =>
    readdirSync(exercises)
      .filter((ex) => existsSync(new URL(`${ex}/catalog.json`, exercises)))
      .map((ex) => ({
        ex,
        motionId: JSON.parse(readFileSync(new URL(`${ex}/catalog.json`, exercises), 'utf8')).motion_id as string | null,
      }));
  /** motion_id 不是 null 時，要有 motions/<motion_id>.json，而且通過格式檢查、id 一致。 */
  const checkMotionId = (motionId: string) => expect(readMotion(motionId).motion.id).toBe(motionId);

  it('每個不是 null 的 motion_id 都對得到通過格式檢查的動作檔；四個新動作都已填（PM 12/11 定）', () => {
    const linked = catalogMotionIds().filter((c) => c.motionId !== null);
    for (const { motionId } of linked) checkMotionId(motionId as string);
    expect(linked.map((c) => c.ex)).toEqual(
      expect.arrayContaining(['goblet_squat', 'shoulder_press', 'bent_over_row', 'lateral_raise']),
    );
    for (const { ex, motionId } of linked) expect(motionId).toBe(ex);
  });

  it('不存在的 motion_id 會被擋', () => {
    expect(() => checkMotionId('no_such_motion_for_test')).toThrow(/ENOENT/);
  });
});
