import { Euler, MathUtils, Quaternion } from 'three';
import { JOINT_NAMES, type JointName } from './joints';
import type { Keyframe, Motion, MotionError } from './motion-format';

/** 每個關節相對站姿的旋轉。 */
export type JointRotations = Record<JointName, Quaternion>;

interface PreparedKeyframe {
  phase: number;
  rotations: JointRotations;
}

/**
 * 歐拉角只在檔案裡用（好讀好改）；載入後每個關鍵姿勢轉一次四元數，之後都用快取。
 * 快取認的是 keyframes 這個陣列：讀進來之後當唯讀，要改姿勢就重新 parseMotion。
 */
const prepared = new WeakMap<readonly Keyframe[], PreparedKeyframe[]>();

/** 動作檔的一組歐拉角（度，XYZ 順序）轉四元數。 */
export function toQuaternion([x, y, z]: readonly [number, number, number]): Quaternion {
  const euler = new Euler(MathUtils.degToRad(x), MathUtils.degToRad(y), MathUtils.degToRad(z), 'XYZ');
  return new Quaternion().setFromEuler(euler);
}

function prepare(keyframes: readonly Keyframe[]): PreparedKeyframe[] {
  let frames = prepared.get(keyframes);
  if (!frames) {
    // 沒過 parseMotion 的輸入也擋：進度亂了，內插的 t 會跑出 0–1，姿勢就外插歪掉。
    const ordered =
      keyframes.length >= 2 &&
      keyframes[0].phase === 0 &&
      keyframes.every((k, i) => k.phase < 1 && (i === 0 || k.phase > keyframes[i - 1].phase));
    if (!ordered) throw new RangeError('關鍵姿勢要至少 2 個，第一個在 0，進度遞增且小於 1');
    frames = keyframes.map(({ phase, joints }) => {
      const rotations = {} as JointRotations;
      for (const name of JOINT_NAMES) {
        rotations[name] = toQuaternion(joints[name] ?? [0, 0, 0]);
      }
      return { phase, rotations };
    });
    prepared.set(keyframes, frames);
  }
  return frames;
}

/**
 * 動作進度 `phase` 時每個關節的旋轉（沒列在動作檔的關節是站姿，單位四元數）。
 * `phase` 會繞回 0–1：1 等於 0、1.25 等於 0.25，所以循環接得上。
 * 兩個關鍵姿勢之間用球面內插，走最短的那條路。
 * `motion` 要先過 parseMotion（第一個關鍵姿勢在 0、進度遞增）；不是的話丟 RangeError。
 */
export function sample(motion: Pick<Motion, 'keyframes'>, phase: number): JointRotations {
  if (!Number.isFinite(phase)) throw new RangeError(`phase 要是有限的數字，拿到 ${phase}`);
  const frames = prepare(motion.keyframes);
  const p = phase - Math.floor(phase);

  let i = frames.length - 1;
  while (i > 0 && frames[i].phase > p) i--;
  const from = frames[i];
  const to = frames[(i + 1) % frames.length];
  const end = i + 1 < frames.length ? to.phase : 1;
  const t = (p - from.phase) / (end - from.phase);

  const rotations = {} as JointRotations;
  for (const name of JOINT_NAMES) {
    rotations[name] = new Quaternion().slerpQuaternions(from.rotations[name], to.rotations[name], t);
  }
  return rotations;
}

/**
 * 常見錯誤版在進度 `phase` 時每個關節的旋轉：正確版的姿勢，再把覆寫表列到的關節換掉。
 * 覆寫表裡出現過的關節整個循環都照覆寫表（某個覆寫姿勢沒列＝那裡是站姿），沒出現過的照正確版。
 */
export function sampleError(
  motion: Pick<Motion, 'keyframes'>,
  error: Pick<MotionError, 'overrides'>,
  phase: number,
): JointRotations {
  const rotations = sample(motion, phase);
  const overridden = sample({ keyframes: error.overrides }, phase);
  for (const name of overriddenJoints(error.overrides)) rotations[name] = overridden[name];
  return rotations;
}

const overriddenCache = new WeakMap<readonly Keyframe[], JointName[]>();

/** 覆寫表裡任何一個姿勢列到的關節。 */
function overriddenJoints(overrides: readonly Keyframe[]): JointName[] {
  let names = overriddenCache.get(overrides);
  if (!names) {
    const listed = new Set(overrides.flatMap(({ joints }) => Object.keys(joints)));
    names = JOINT_NAMES.filter((name) => listed.has(name));
    overriddenCache.set(overrides, names);
  }
  return names;
}
