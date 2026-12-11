/// <reference types="node" />
// 這支測試要讀 repo 根目錄的動作檔（motions/），需要 Node 的型別。
import { readdirSync, readFileSync } from 'node:fs';
import { Quaternion, type Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { JOINT_NAMES } from './joints';
import { MAX_MOTION_BYTES, type Motion, motionJsonSchema, parseMotion } from './motion-format';
import { applyPose, parsePoseParam, poseToJointPositions } from './pose';
import { createRig } from './rig';
import { sample, toQuaternion } from './sampler';

const MOTIONS_DIR = new URL('../../../../motions/', import.meta.url);
const readMotionsFile = (file: string) => readFileSync(new URL(file, MOTIONS_DIR), 'utf8');
const curlText = readMotionsFile('bicep_curl.json');
const curl = (): Motion => parseMotion(curlText);
/** 四元數 angleTo 在兩個一樣的旋轉上也有約 3e-8 的數值誤差。 */
const SAME = 1e-6;

/** 拿真的彎舉檔改一個地方，做成壞檔。 */
function broken(edit: (motion: Record<string, any>) => void): string {
  const motion = JSON.parse(curlText);
  edit(motion);
  return JSON.stringify(motion, null, 2);
}

describe('動作檔格式', () => {
  it('真的彎舉檔通過，而且小於 5120 位元組', () => {
    expect(curl().id).toBe('bicep_curl');
    expect(Buffer.byteLength(curlText)).toBeLessThan(MAX_MOTION_BYTES);
  });

  it('motions/ 底下每個動作檔都通過，檔名等於 id', () => {
    const files = readdirSync(MOTIONS_DIR).filter((f) => f.endsWith('.json') && f !== 'motion.schema.json');
    expect(files).toContain('bicep_curl.json');
    for (const file of files) expect(parseMotion(readMotionsFile(file)).id, file).toBe(file.replace(/\.json$/, ''));
  });

  it('拒絕超過 5120 位元組的檔（內容合格，只是太大）', () => {
    const padded = curlText + ' '.repeat(MAX_MOTION_BYTES);
    expect(() => parseMotion(padded)).toThrow(/5120/);
  });

  it('拒絕不在清單裡的關節名稱', () => {
    const text = broken((m) => {
      m.keyframes[1].joints.left_pinky = [0, 0, 10];
    });
    expect(() => parseMotion(text)).toThrow(/left_pinky/);
  });

  it('拒絕少了出處欄的檔', () => {
    const text = broken((m) => {
      delete m.source;
    });
    expect(() => parseMotion(text)).toThrow(/source/);
  });

  it('也拒絕：第一個關鍵姿勢不在 0、進度沒遞增、角度不是整數、不是 JSON', () => {
    const notAtZero = broken((m) => {
      m.keyframes[0].phase = 0.1;
    });
    const notIncreasing = broken((m) => {
      m.keyframes[1].phase = 0;
    });
    const fractional = broken((m) => {
      m.keyframes[1].joints.left_elbow = [-140.5, 0, 0];
    });
    expect(() => parseMotion(notAtZero)).toThrow(/phase 0/);
    expect(() => parseMotion(notIncreasing)).toThrow(/strictly increase/);
    expect(() => parseMotion(fractional)).toThrow(/left_elbow/);
    expect(() => parseMotion('{')).toThrow(/JSON/);
  });

  it('motions/motion.schema.json 跟程式裡的格式一致（改了格式要重跑匯出腳本）', () => {
    expect(JSON.parse(readMotionsFile('motion.schema.json'))).toEqual(motionJsonSchema());
  });
});

/** 兩組關節旋轉的最大差（弧度）。 */
function maxAngleBetween(a: Record<string, Quaternion>, b: Record<string, Quaternion>): number {
  return Math.max(...JOINT_NAMES.map((name) => a[name].angleTo(b[name])));
}

describe('取樣器 sample', () => {
  it('進度 0 與 1 的姿勢相同，快到 1 時也接近 0（循環接得上）', () => {
    const motion = curl();
    expect(maxAngleBetween(sample(motion, 0), sample(motion, 1))).toBeLessThan(SAME);
    expect(maxAngleBetween(sample(motion, 0), sample(motion, 1 - 1e-6))).toBeLessThan(1e-4);
  });

  it('進度超出 0–1 會繞回；不是數字就丟錯', () => {
    const motion = curl();
    expect(maxAngleBetween(sample(motion, 1.25), sample(motion, 0.25))).toBeLessThan(SAME);
    expect(maxAngleBetween(sample(motion, -0.25), sample(motion, 0.75))).toBeLessThan(SAME);
    expect(() => sample(motion, Number.NaN)).toThrow(RangeError);
  });

  it('沒過格式檢查、進度亂掉的關鍵姿勢直接丟錯，不外插', () => {
    const joints = { left_elbow: [-5, 0, 0] as [number, number, number] };
    const bad = (...phases: number[]) => ({ keyframes: phases.map((phase) => ({ phase, joints })) });
    expect(() => sample(bad(0.2, 0.6), 0.1)).toThrow(RangeError);
    expect(() => sample(bad(0, 0.6, 0.4), 0.5)).toThrow(RangeError);
    expect(() => sample(bad(0), 0.5)).toThrow(RangeError);
  });

  it('關鍵姿勢上取樣，就是檔案寫的角度；沒列的關節是站姿', () => {
    const top = sample(curl(), 0.5);
    expect(top.left_elbow.angleTo(toQuaternion([-140, 0, 0]))).toBeLessThan(SAME);
    expect(top.head.angleTo(new Quaternion())).toBe(0);
  });

  it('內插走最短路徑：轉 170° 到 -170° 是經過 180°，不是繞回 0°', () => {
    const turn = {
      keyframes: [
        { phase: 0, joints: { head: [0, 170, 0] as [number, number, number] } },
        { phase: 0.5, joints: { head: [0, -170, 0] as [number, number, number] } },
      ],
    };
    const mid = sample(turn, 0.25).head;
    expect(mid.angleTo(toQuaternion([0, 180, 0]))).toBeLessThan(SAME);
    expect(mid.angleTo(new Quaternion())).toBeCloseTo(Math.PI, 6);
  });
});

/** 肩、肘、腕三點在手肘的夾角（度），跟後端的肘角一樣算法：180 = 伸直。 */
function elbowAngle(p: Record<string, Vector3>, side: 'left' | 'right'): number {
  const toShoulder = p[`${side}_shoulder`].clone().sub(p[`${side}_elbow`]);
  const toWrist = p[`${side}_wrist`].clone().sub(p[`${side}_elbow`]);
  return (toShoulder.angleTo(toWrist) * 180) / Math.PI;
}

describe('關節位置 poseToJointPositions', () => {
  // 門檻跟期中計次規則一致（exercises/bicep_curl/rules.json）：手放下 > 150°，舉到頂 < 70°。
  it('進度 0 手肘伸直（> 150°），進度 0.5 彎到頂（< 70°），兩手都是', () => {
    const bottom = poseToJointPositions(curl(), 0);
    const top = poseToJointPositions(curl(), 0.5);
    for (const side of ['left', 'right'] as const) {
      expect(elbowAngle(bottom, side)).toBeGreaterThan(150);
      expect(elbowAngle(top, side)).toBeLessThan(70);
    }
  });

  // PM 12/11 定：進度 0.5 就是最高點；「在兩個關鍵姿勢之間」另用 0.25 測。
  it('進度 0.25 的手肘角度嚴格在最低點（進度 0）與最高點（進度 0.5）之間，兩手都是', () => {
    const motion = curl();
    const [bottom, quarter, top] = [0, 0.25, 0.5].map((phase) => poseToJointPositions(motion, phase));
    for (const side of ['left', 'right'] as const) {
      expect(elbowAngle(quarter, side)).toBeLessThan(elbowAngle(bottom, side) - 1);
      expect(elbowAngle(quarter, side)).toBeGreaterThan(elbowAngle(top, side) + 1);
    }
  });

  it('從 0 到 1 每一點的手肘角度都不超出兩個關鍵姿勢：先一路彎到 0.5、再一路放回', () => {
    const motion = curl();
    const angleAt = (phase: number) => elbowAngle(poseToJointPositions(motion, phase), 'left');
    const bottom = angleAt(0);
    const top = angleAt(0.5);
    const steps = Array.from({ length: 21 }, (_, i) => angleAt(i / 20));
    for (const a of steps) {
      expect(a).toBeLessThanOrEqual(bottom + 1e-9);
      expect(a).toBeGreaterThanOrEqual(top - 1e-9);
    }
    for (let i = 1; i <= 10; i++) expect(steps[i]).toBeLessThan(steps[i - 1]);
    for (let i = 11; i <= 20; i++) expect(steps[i]).toBeGreaterThan(steps[i - 1]);
  });

  it('只有前臂在動：肩、肘位置整個動作都不變，到頂時手腕在手肘前上方', () => {
    const bottom = poseToJointPositions(curl(), 0);
    const top = poseToJointPositions(curl(), 0.5);
    for (const name of ['left_shoulder', 'left_elbow', 'right_shoulder', 'right_elbow', 'head'] as const) {
      expect(top[name].distanceTo(bottom[name]), name).toBeLessThan(1e-9);
    }
    expect(top.left_wrist.y).toBeGreaterThan(top.left_elbow.y);
    expect(top.left_wrist.z).toBeGreaterThan(top.left_elbow.z);
  });
});

describe('套到人偶 applyPose', () => {
  it('列到的關節照轉，沒列的回到站姿', () => {
    const rig = createRig();
    rig.joints.head.rotation.y = 1;
    const curled = toQuaternion([-140, 0, 0]);
    applyPose(rig, { left_elbow: curled });
    expect(rig.joints.left_elbow.quaternion.angleTo(curled)).toBeLessThan(SAME);
    expect(rig.joints.head.quaternion.angleTo(new Quaternion())).toBe(0);
  });
});

describe('dev 頁的 ?pose=', () => {
  it('讀得懂「關節:x,y,z」用分號隔開', () => {
    expect(parsePoseParam('left_elbow:-140,0,0;right_elbow:-140,0,0')).toEqual({
      left_elbow: [-140, 0, 0],
      right_elbow: [-140, 0, 0],
    });
  });

  it('關節不在清單、少一個角度、不是整數都丟錯', () => {
    expect(() => parsePoseParam('left_pinky:0,0,0')).toThrow(/left_pinky/);
    expect(() => parsePoseParam('left_elbow:-140,0')).toThrow(/pose/);
    expect(() => parsePoseParam('left_elbow:-140.5,0,0')).toThrow(/pose/);
  });

  it('多一個冒號、同一個關節寫兩次、__proto__ 也丟錯', () => {
    expect(() => parsePoseParam('left_elbow:-140,0,0:junk')).toThrow(/關節:x,y,z/);
    expect(() => parsePoseParam('left_elbow:-10,0,0;left_elbow:-140,0,0')).toThrow(/兩次/);
    expect(() => parsePoseParam('__proto__:0,0,0')).toThrow(/__proto__/);
  });
});
