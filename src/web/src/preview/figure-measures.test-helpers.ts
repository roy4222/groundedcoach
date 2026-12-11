/// <reference types="node" />
/**
 * 量人偶（ROY-641）：只給測試用。檔名是 *.test-helpers.ts（vitest 不當成測試檔收）；會讀 node:fs，正式程式不要 import。
 *
 * 讀動作檔與後端規則檔，把每個進度的關節位置算出來，
 * 再用跟後端 features.py 同樣的算法量角度。後端量的是影片裡的 2D 點，所以這裡也先投影：
 * 側面（丟掉左右 x，看 z–y）或正面（丟掉前後 z，看 x–y）。
 *
 * 人偶座標：腳底 y = 0、面向 +z、人偶的左邊在 +x（joints.ts）。腳貼地（planting.ts）已經算進去。
 */
import { existsSync, readFileSync } from 'node:fs';
import { Vector2, Vector3 } from 'three';
import { JOINT_NAMES, type JointName } from './joints';
import { type Motion, type MotionError, parseMotion } from './motion-format';
import { applyPose } from './pose';
import { createRig, type Rig } from './rig';
import { type JointRotations, sample, sampleError } from './sampler';

export const REPO = new URL('../../../../', import.meta.url);

/** 動作檔原文與解析結果。 */
export function readMotion(id: string): { text: string; motion: Motion } {
  const text = readFileSync(new URL(`motions/${id}.json`, REPO), 'utf8');
  return { text, motion: parseMotion(text) };
}

export interface FormCheck {
  id: string;
  feature: string;
  op: '>' | '<';
  value: number;
}

export interface ExerciseRules {
  counter: { feature: string; enter_threshold: number; exit_threshold: number; direction: string };
  form_checks: FormCheck[];
}

/** 後端規則檔的路徑（A 區塊的票各自加：src/groundedcoach/exercises/<id>/rules.json）。 */
export const rulesFile = (exerciseId: string) => new URL(`src/groundedcoach/exercises/${exerciseId}/rules.json`, REPO);

/** 讀後端規則檔；還沒有（A 區塊的票還沒合併）就丟錯，說是哪張票。 */
export function readRules(exerciseId: string, ticket: string): ExerciseRules {
  const file = rulesFile(exerciseId);
  if (!existsSync(file)) throw new Error(`後端還沒有 ${exerciseId} 的規則檔（${ticket} 合併後才有）：${file.pathname}`);
  return JSON.parse(readFileSync(file, 'utf8')) as ExerciseRules;
}

export function ruleOf(rules: ExerciseRules, id: string): FormCheck {
  const rule = rules.form_checks.find((r) => r.id === id);
  if (!rule) throw new Error(`規則檔沒有 ${id}；有的是 ${rules.form_checks.map((r) => r.id).join('、')}`);
  return rule;
}

/** 規則判「出錯」嗎（`feature op value` 成立＝出錯，跟後端一樣）。 */
export const violates = (rule: FormCheck, value: number) => (rule.op === '>' ? value > rule.value : value < rule.value);

export type Positions = Record<JointName, Vector3>;

/** 一個進度的姿勢：關節位置，以及套好姿勢的人偶（看手、啞鈴、腳用）。 */
export interface Frame {
  phase: number;
  p: Positions;
  rig: Rig;
}

/** 整個循環切成 `steps` 份（0 到 1，不含 1），每份套一次姿勢。 */
export function frames(rotationsAt: (phase: number) => JointRotations, steps = 40): Frame[] {
  return Array.from({ length: steps }, (_, i) => {
    const phase = i / steps;
    const rig = createRig();
    applyPose(rig, rotationsAt(phase));
    rig.root.updateMatrixWorld(true);
    const p = {} as Positions;
    for (const name of JOINT_NAMES) p[name] = rig.joints[name].getWorldPosition(new Vector3());
    return { phase, p, rig };
  });
}

export const demoFrames = (motion: Motion, steps?: number) => frames((phase) => sample(motion, phase), steps);
export const errorFrames = (motion: Motion, error: MotionError, steps?: number) =>
  frames((phase) => sampleError(motion, error, phase), steps);

/** 側面（從人偶左邊看）：橫軸是前後 z（往前為正），縱軸是高度 y。 */
export const side = (v: Vector3) => new Vector2(v.z, v.y);
/** 正面：橫軸是左右 x，縱軸是高度 y。 */
export const front = (v: Vector3) => new Vector2(v.x, v.y);

const DEG = 180 / Math.PI;

/** 三點夾角（度，在 b）：先投影到 `view`，跟後端 helpers.angle 一樣是 2D。 */
export function angle(a: Vector3, b: Vector3, c: Vector3, view: (v: Vector3) => Vector2): number {
  const ba = view(a).sub(view(b));
  const bc = view(c).sub(view(b));
  return Math.acos(Math.min(1, Math.max(-1, ba.dot(bc) / (ba.length() * bc.length())))) * DEG;
}

export const mid = (a: Vector3, b: Vector3) => a.clone().add(b).multiplyScalar(0.5);
export const hipMid = (p: Positions) => mid(p.left_hip, p.right_hip);
export const shoulderMid = (p: Positions) => mid(p.left_shoulder, p.right_shoulder);

/** 從 `from` 到 `to` 的線偏離「正上方」幾度（側面看）；往前（+z）為正，往後為負。 */
export function leanFromVertical(from: Vector3, to: Vector3): number {
  const d = side(to).sub(side(from));
  return Math.atan2(d.x, d.y) * DEG;
}

/** 軀幹（兩髖中點→兩肩中點）跟垂直線的夾角（度，側面看），跟後端 trunk_tilt 一樣不分前後。 */
export const trunkTilt = (p: Positions) => Math.abs(leanFromVertical(hipMid(p), shoulderMid(p)));

/** 軀幹長（兩髖中點到兩肩中點，2D 側面），後端把距離除以它。 */
export const torsoLength = (p: Positions) => side(shoulderMid(p)).distanceTo(side(hipMid(p)));

export const range = (values: number[]) => Math.max(...values) - Math.min(...values);
