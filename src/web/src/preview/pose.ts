import { Quaternion, Vector3 } from 'three';
import { z } from 'zod';
import { JOINT_NAMES, type JointName } from './joints';
import { type JointAngles, jointAnglesSchema, type Motion } from './motion-format';
import { plantFeet } from './planting';
import { createRig, type Rig } from './rig';
import { type JointRotations, sample } from './sampler';

const REST = new Quaternion();

/** 把關節旋轉套到人偶上；沒給的關節回到站姿。再把整個人偶移到腳貼地（planting.ts，站姿時不動）。 */
export function applyPose(rig: Rig, rotations: Partial<JointRotations>): void {
  for (const name of JOINT_NAMES) rig.joints[name].quaternion.copy(rotations[name] ?? REST);
  plantFeet(rig);
}

/** 只拿來算位置的人偶：不加進場景、不畫，建一次重複用。 */
let skeleton: Rig | null = null;

/**
 * 動作進度 `phase` 時每個關節的 3D 位置，不需要畫面（給標準姿勢疊圖用）。
 * 座標是人偶自己的：腳底 y = 0、面向 +z、人偶的左邊在 +x，單位跟人偶一樣（全身約 2.2 高）。
 */
export function poseToJointPositions(motion: Pick<Motion, 'keyframes'>, phase: number): Record<JointName, Vector3> {
  skeleton ??= createRig();
  applyPose(skeleton, sample(motion, phase));
  skeleton.root.updateMatrixWorld(true);
  const positions = {} as Record<JointName, Vector3>;
  for (const name of JOINT_NAMES) positions[name] = skeleton.joints[name].getWorldPosition(new Vector3());
  return positions;
}

/**
 * dev 頁 `?pose=` 的值：`left_elbow:-140,0,0;right_elbow:-140,0,0`，手調姿勢用。
 * 格式跟動作檔的 `joints` 一樣（關節要在清單裡、整數度）；不合、同一個關節寫兩次都丟錯。
 */
export function parsePoseParam(raw: string): JointAngles {
  const joints = new Map<string, number[]>();
  for (const item of raw.split(';').filter((s) => s.trim() !== '')) {
    const parts = item.split(':');
    const name = parts[0].trim();
    if (parts.length !== 2) throw new Error(`?pose= 寫錯了（${item}）：要寫成「關節:x,y,z」`);
    // 先對清單：`__proto__` 這種名字 zod 的 strict 物件不會擋。
    if (!(JOINT_NAMES as readonly string[]).includes(name)) throw new Error(`?pose= 寫錯了：${name} 不在關節清單裡`);
    if (joints.has(name)) throw new Error(`?pose= 寫錯了：${name} 寫了兩次`);
    joints.set(name, parts[1].split(',').map((s) => (s.trim() === '' ? Number.NaN : Number(s))));
  }
  const parsed = jointAnglesSchema.safeParse(Object.fromEntries(joints));
  if (!parsed.success) throw new Error(`?pose= 寫錯了（${raw}）：\n${z.prettifyError(parsed.error)}`);
  return parsed.data;
}
