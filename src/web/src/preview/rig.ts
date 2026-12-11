import { Euler, Group, Mesh, type MeshBasicMaterial, Object3D, Quaternion, Vector3 } from 'three';
import { JOINT_NAMES, JOINT_PARENT, type JointName } from './joints';
import { createToonMaterials, type PaletteKey, type ToonMaterials } from './materials';
import { addOutlineHull, createOutlineMaterial, type PartShape, shapeGeometry } from './outline';

export interface Rig {
  /** 人偶根節點：腳底在 y = 0，面向 +z。 */
  root: Group;
  /** 關節表：每個名稱對應一個 Object3D，轉它就帶動下層的關節與身體部位。 */
  joints: Record<JointName, Object3D>;
}

export interface CreateRigOptions {
  /** 卡通材質；不給就自己建一組。 */
  materials?: ToonMaterials;
  /** 描邊材質；不給就自己建一個。 */
  outline?: MeshBasicMaterial;
}

/** 站姿（手垂在身側、掌心朝前）時，每個關節相對上一層關節的位置。整個人偶約 2.2 單位高。 */
const REST_OFFSET: Readonly<Record<JointName, Vector3>> = {
  pelvis: new Vector3(0, 0.95, 0),
  spine: new Vector3(0, 0.14, 0),
  chest: new Vector3(0, 0.3, 0),
  head: new Vector3(0, 0.2, 0),
  left_shoulder: new Vector3(0.29, 0.08, 0),
  left_elbow: new Vector3(0.03, -0.34, 0),
  left_wrist: new Vector3(0.03, -0.3, 0),
  right_shoulder: new Vector3(-0.29, 0.08, 0),
  right_elbow: new Vector3(-0.03, -0.34, 0),
  right_wrist: new Vector3(-0.03, -0.3, 0),
  left_hip: new Vector3(0.11, -0.06, 0),
  left_knee: new Vector3(0, -0.42, 0),
  left_ankle: new Vector3(0, -0.405, 0),
  right_hip: new Vector3(-0.11, -0.06, 0),
  right_knee: new Vector3(0, -0.42, 0),
  right_ankle: new Vector3(0, -0.405, 0),
};

const SIDES = [
  { sign: 1, prefix: 'left' },
  { sign: -1, prefix: 'right' },
] as const;

const UP = new Vector3(0, 1, 0);
/** 讓沿 y 軸的膠囊／圓柱改成沿 x 軸（左右）。 */
const ALONG_X = new Euler(0, 0, Math.PI / 2);
/** 讓沿 y 軸的膠囊／圓柱改成沿 z 軸（前後）。 */
const ALONG_Z = new Euler(Math.PI / 2, 0, 0);

const HEAD_RADIUS = 0.3;
const HEAD_CENTER = new Vector3(0, 0.3, 0);

interface Placement {
  position?: Vector3;
  rotation?: Euler;
  quaternion?: Quaternion;
  scale?: Vector3;
}

/** 掛身體部位的小工具：每個部位都是卡通材質的本體＋一個描邊殼。 */
function partBuilder(materials: ToonMaterials, outline: MeshBasicMaterial) {
  const part = (
    joint: Object3D,
    name: string,
    shape: PartShape,
    color: PaletteKey,
    placement: Placement = {},
  ): Mesh => {
    const mesh = new Mesh(shapeGeometry(shape), materials[color]);
    mesh.name = name;
    if (placement.position) mesh.position.copy(placement.position);
    if (placement.quaternion) mesh.quaternion.copy(placement.quaternion);
    else if (placement.rotation) mesh.quaternion.setFromEuler(placement.rotation);
    if (placement.scale) mesh.scale.copy(placement.scale);
    joint.add(mesh);
    addOutlineHull(mesh, shape, outline);
    return mesh;
  };

  /** 從關節拉到下一個關節的一節肢體（膠囊）。 */
  const segment = (joint: Object3D, name: string, to: Vector3, radius: number) =>
    part(joint, name, { kind: 'capsule', radius, height: to.length() }, 'limb', {
      position: to.clone().multiplyScalar(0.5),
      quaternion: new Quaternion().setFromUnitVectors(UP, to.clone().normalize()),
    });

  return { part, segment };
}

type Part = ReturnType<typeof partBuilder>['part'];

/** 沒有臉的頭，加一條紅頭帶，後腦勺打結、垂兩條帶尾。 */
function addHead(part: Part, head: Object3D) {
  part(head, 'head', { kind: 'sphere', radius: HEAD_RADIUS }, 'body', { position: HEAD_CENTER });
  // 頭帶比頭的最大半徑再大一點，整圈都浮在頭皮外。
  const bandCenter = HEAD_CENTER.clone().add(new Vector3(0, 0.06, 0));
  part(head, 'headband', { kind: 'cylinder', radius: HEAD_RADIUS + 0.01, height: 0.08 }, 'band', {
    position: bandCenter,
  });
  const knot = bandCenter.clone().add(new Vector3(0, 0, -(HEAD_RADIUS + 0.03)));
  part(head, 'headband_knot', { kind: 'sphere', radius: 0.045 }, 'band', { position: knot });
  for (const { sign, prefix } of SIDES) {
    part(head, `headband_tail_${prefix}`, { kind: 'capsule', radius: 0.022, height: 0.12 }, 'band', {
      position: knot.clone().add(new Vector3(0.04 * sign, -0.07, -0.04)),
      rotation: new Euler(-0.6, 0, 0.35 * sign),
    });
  }
}

/** 手掌與啞鈴：掌心朝前握住，握把沿左右方向，兩片黃色片子。 */
function addHandWithDumbbell(part: Part, wrist: Object3D, prefix: 'left' | 'right') {
  const grip = new Vector3(0, -0.05, 0);
  part(wrist, `${prefix}_hand`, { kind: 'sphere', radius: 0.075 }, 'limb', { position: grip });
  part(wrist, `${prefix}_dumbbell_handle`, { kind: 'cylinder', radius: 0.024, height: 0.24 }, 'handle', {
    position: grip,
    rotation: ALONG_X,
  });
  for (const x of [-0.09, 0.09]) {
    part(wrist, `${prefix}_dumbbell_plate_${x < 0 ? 'neg' : 'pos'}x`, { kind: 'cylinder', radius: 0.11, height: 0.05 }, 'plate', {
      position: grip.clone().add(new Vector3(x, 0, 0)),
      rotation: ALONG_X,
    });
  }
}

function addBody(joints: Record<JointName, Object3D>, materials: ToonMaterials, outline: MeshBasicMaterial) {
  const { part, segment } = partBuilder(materials, outline);

  // 軀幹是一整塊前後壓扁的灰色膠囊（像連帽衣），掛在 spine：彎腰時整塊一起動。
  // 分成好幾節會在接縫冒出描邊，看起來像毛毛蟲。
  part(joints.spine, 'torso', { kind: 'capsule', radius: 0.27, height: 0.22 }, 'body', {
    position: new Vector3(0, 0.12, 0),
    scale: new Vector3(1, 1, 0.82),
  });
  // 骨盆是一小段黑色短褲，從軀幹下緣露出來，把兩條腿接起來。
  part(joints.pelvis, 'hips', { kind: 'capsule', radius: 0.11, height: 0.13 }, 'limb', {
    position: new Vector3(0, -0.07, 0),
    rotation: ALONG_X,
  });
  addHead(part, joints.head);

  for (const { prefix } of SIDES) {
    segment(joints[`${prefix}_shoulder`], `${prefix}_upper_arm`, REST_OFFSET[`${prefix}_elbow`], 0.062);
    segment(joints[`${prefix}_elbow`], `${prefix}_forearm`, REST_OFFSET[`${prefix}_wrist`], 0.056);
    addHandWithDumbbell(part, joints[`${prefix}_wrist`], prefix);
    segment(joints[`${prefix}_hip`], `${prefix}_thigh`, REST_OFFSET[`${prefix}_knee`], 0.072);
    segment(joints[`${prefix}_knee`], `${prefix}_shin`, REST_OFFSET[`${prefix}_ankle`], 0.064);
    // 腳掌朝前；腳踝離地 0.065、腳掌半徑 0.065，腳底剛好落在 y = 0（小腿半徑較小，不會穿出地面）。
    part(joints[`${prefix}_ankle`], `${prefix}_foot`, { kind: 'capsule', radius: 0.065, height: 0.1 }, 'limb', {
      position: new Vector3(0, 0, 0.05),
      rotation: ALONG_Z,
    });
  }
}

/** 建一個站著、兩手各拿一個啞鈴的 Q 版人偶。 */
export function createRig(options: CreateRigOptions = {}): Rig {
  const root = new Group();
  root.name = 'figure';
  const joints = {} as Record<JointName, Object3D>;
  // JOINT_NAMES 的順序保證上一層先建好。
  for (const name of JOINT_NAMES) {
    const joint = new Object3D();
    joint.name = name;
    joint.position.copy(REST_OFFSET[name]);
    const parentName = JOINT_PARENT[name];
    (parentName === null ? root : joints[parentName]).add(joint);
    joints[name] = joint;
  }
  addBody(
    joints,
    options.materials ?? createToonMaterials(),
    options.outline ?? createOutlineMaterial(),
  );
  return { root, joints };
}
