/// <reference types="node" />
// 這支測試要讀 repo 根目錄的動作檔（motions/）與後端規則（src/groundedcoach/exercises/），需要 Node 的型別。
import { readFileSync } from 'node:fs';
import { Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { JOINT_NAMES, type JointName } from './joints';
import { checkErrorRules, type Motion, MotionFormatError, parseMotion } from './motion-format';
import { applyPose } from './pose';
import { createRig } from './rig';
import { type JointRotations, sample, sampleError } from './sampler';

const REPO = new URL('../../../../', import.meta.url);
const curlText = readFileSync(new URL('motions/bicep_curl.json', REPO), 'utf8');
const curl = (): Motion => parseMotion(curlText);

/** 後端的彎舉規則（期中 exercises/bicep_curl.json:21-29 搬過來的那份）。 */
interface FormCheck {
  id: string;
  feature: string;
  op: string;
  value: number;
}
const curlRules: { form_checks: FormCheck[] } = JSON.parse(
  readFileSync(new URL('src/groundedcoach/exercises/bicep_curl/rules.json', REPO), 'utf8'),
);
const curlRuleIds = curlRules.form_checks.map((rule) => rule.id);

/** 拿真的彎舉檔改一個地方。 */
function edited(edit: (motion: Record<string, any>) => void): Motion {
  const motion = JSON.parse(curlText);
  edit(motion);
  return parseMotion(JSON.stringify(motion));
}

describe('常見錯誤版的格式', () => {
  it('彎舉有 upper_arm_swing 錯誤版：對到同名規則、上臂（肩關節底下那節）標紅', () => {
    const swing = curl().errors.find((e) => e.id === 'upper_arm_swing');
    expect(swing?.rule_id).toBe('upper_arm_swing');
    expect(swing?.highlight).toEqual(['left_shoulder', 'right_shoulder']);
  });

  it('先紅後綠：rule_id 不在彎舉規則裡（假 id）會被擋；真的 upper_arm_swing 通過', () => {
    const fake = edited((m) => {
      m.errors[0].rule_id = 'fake_rule_for_test';
    });
    expect(() => checkErrorRules(fake, curlRuleIds)).toThrow(MotionFormatError);
    expect(() => checkErrorRules(fake, curlRuleIds)).toThrow(/fake_rule_for_test/);
    expect(() => checkErrorRules(curl(), curlRuleIds)).not.toThrow();
  });

  it('標紅的關節不在清單、沒有標紅的關節、錯誤版 id 重複，都不收', () => {
    const badJoint = JSON.parse(curlText);
    badJoint.errors[0].highlight = ['left_pinky'];
    expect(() => parseMotion(JSON.stringify(badJoint))).toThrow(/errors\[0\]\.highlight\[0\]/);
    const noHighlight = JSON.parse(curlText);
    noHighlight.errors[0].highlight = [];
    expect(() => parseMotion(JSON.stringify(noHighlight))).toThrow(/highlight/);
    const duplicate = JSON.parse(curlText);
    duplicate.errors.push(structuredClone(duplicate.errors[0]));
    expect(() => parseMotion(JSON.stringify(duplicate))).toThrow(/duplicate/);
  });
});

/** 把一組旋轉套到人偶，取各關節的位置。 */
function positionsOf(rotations: JointRotations): Record<JointName, Vector3> {
  const rig = createRig();
  applyPose(rig, rotations);
  rig.root.updateMatrixWorld(true);
  const out = {} as Record<JointName, Vector3>;
  for (const name of JOINT_NAMES) out[name] = rig.joints[name].getWorldPosition(new Vector3());
  return out;
}

/**
 * 上臂角度：肘、肩、髖三點在肩膀的夾角（度），跟後端 upper_arm_angle 同算法（features.py）。
 * 後端量的是影片裡的 2D 點，這條規則只在側面拍（required_view 有 side），所以先投影到側面（丟掉左右 x）再量。
 */
function upperArmAngle(p: Record<JointName, Vector3>, side: 'left' | 'right'): number {
  const sideView = (v: Vector3) => new Vector3(0, v.y, v.z);
  const toElbow = sideView(p[`${side}_elbow`].clone().sub(p[`${side}_shoulder`]));
  const toHip = sideView(p[`${side}_hip`].clone().sub(p[`${side}_shoulder`]));
  return (toElbow.angleTo(toHip) * 180) / Math.PI;
}

/** 一個循環裡上臂角度的範圍（最大減最小），跟後端 upper_arm_range_deg 一樣。 */
function upperArmRange(rotationsAt: (phase: number) => JointRotations, side: 'left' | 'right'): number {
  const angles = Array.from({ length: 41 }, (_, i) => upperArmAngle(positionsOf(rotationsAt(i / 40)), side));
  return Math.max(...angles) - Math.min(...angles);
}

describe('常見錯誤版的姿勢', () => {
  const swingRule = curlRules.form_checks.find((rule) => rule.id === 'upper_arm_swing');

  it('上臂晃動：錯誤版的上臂角度範圍超過規則門檻（> 35°），示範版幾乎不動（< 5°），兩手都是', () => {
    expect(swingRule).toMatchObject({ feature: 'upper_arm_range_deg', op: '>' });
    const motion = curl();
    const error = motion.errors[0];
    for (const side of ['left', 'right'] as const) {
      const demo = upperArmRange((phase) => sample(motion, phase), side);
      const swing = upperArmRange((phase) => sampleError(motion, error, phase), side);
      expect(demo, `${side} 示範版`).toBeLessThan(5);
      expect(swing, `${side} 錯誤版`).toBeGreaterThan(swingRule?.value ?? Number.POSITIVE_INFINITY);
    }
  });

  it('不是只換顏色：覆寫表沒列的關節（手肘）跟示範版一樣，有列的（肩膀）不一樣', () => {
    const motion = curl();
    const error = motion.errors[0];
    for (const phase of [0, 0.25, 0.5, 0.75]) {
      const demo = sample(motion, phase);
      const wrong = sampleError(motion, error, phase);
      expect(wrong.left_elbow.angleTo(demo.left_elbow)).toBeLessThan(1e-6);
      expect(wrong.right_elbow.angleTo(demo.right_elbow)).toBeLessThan(1e-6);
      if (phase === 0.5) expect(wrong.left_shoulder.angleTo(demo.left_shoulder)).toBeGreaterThan(0.5);
    }
    // 舉到頂時手肘甩到肩膀前面（人偶面向 +z），放下時在肩膀後面一點：借力甩上去的樣子。
    const top = positionsOf(sampleError(motion, error, 0.5));
    const bottom = positionsOf(sampleError(motion, error, 0));
    expect(top.left_elbow.z - top.left_shoulder.z).toBeGreaterThan(0.2);
    expect(bottom.left_elbow.z).toBeLessThan(bottom.left_shoulder.z);
  });
});
