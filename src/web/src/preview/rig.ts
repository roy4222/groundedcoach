import { Euler, Group, Mesh, Object3D, Quaternion, Vector3 } from 'three';
import { JOINT_NAMES, JOINT_PARENT, type JointName } from './joints';
import { createToonMaterials, type PaletteKey, type ToonMaterials } from './materials';
import type { Motion } from './motion-format';
import { addOutlineHull, createOutlineMaterial, type PartShape, shapeGeometry } from './outline';

export interface Rig {
  /** 人偶根節點：腳底在 y = 0，面向 +z。 */
  root: Group;
  /** 關節表：每個名稱對應一個 Object3D，轉它就帶動下層的關節與身體部位。 */
  joints: Record<JointName, Object3D>;
  /** 每個關節自己掛的身體部位（不含下層關節的）：left_shoulder 是左上臂，left_wrist 是左手和啞鈴。 */
  parts: Record<JointName, Mesh[]>;
  /** 整個人偶共用的材質（含標紅用的），dispose 時一起釋放。 */
  materials: ToonMaterials;
  /** 道具（啞鈴）的網格，setProp 照動作檔的 prop 決定哪些看得到；手掌不算道具。 */
  props: Record<PropSlot, Object3D[]>;
}

/** left／right：那隻手上的啞鈴；goblet：雙手在胸前捧的一個直立啞鈴（掛在 chest）。 */
export type PropSlot = 'left' | 'right' | 'goblet';

/** 站姿（手垂在身側、掌心朝前）時，每個關節相對上一層關節的位置。整個人偶約 2.2 單位高。不要改它的值。 */
export const REST_OFFSET: Readonly<Record<JointName, Vector3>> = {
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
type SidePrefix = (typeof SIDES)[number]['prefix'];

const UP = new Vector3(0, 1, 0);
/** 讓沿 y 軸的膠囊／圓柱改成沿 x 軸（左右）。 */
const ALONG_X = new Euler(0, 0, Math.PI / 2);
/** 讓沿 y 軸的膠囊／圓柱改成沿 z 軸（前後）。 */
const ALONG_Z = new Euler(Math.PI / 2, 0, 0);

const HEAD_RADIUS = 0.3;
const HEAD_CENTER = new Vector3(0, 0.3, 0);

/**
 * 腳掌：掛在腳踝的膠囊，沿 +z（朝前），兩端半球的球心在腳踝座標 z = centerZ ± length / 2。
 * 腳踝離地 0.065、腳掌半徑 0.065，站姿時腳底剛好落在 y = 0。planting.ts 用它找腳底。
 */
export const FOOT = { radius: 0.065, length: 0.1, centerZ: 0.05 } as const;

/**
 * 高腳杯拿法（ROY-641）的啞鈴在 chest 座標的位置：胸前、比肩膀低一點，直立。
 * 雙手的姿勢由動作檔決定（goblet_squat.json 把兩手收到這裡、捧住上端）。
 */
export const GOBLET_CENTER = new Vector3(0, -0.12, 0.36);

interface Placement {
  position?: Vector3;
  rotation?: Euler;
  quaternion?: Quaternion;
  scale?: Vector3;
}

/** 掛身體部位的小工具：每個部位都是卡通材質的本體＋一個描邊殼。整個人偶共用一組材質。 */
function partBuilder(parts: Record<JointName, Mesh[]>, materials: ToonMaterials) {
  const outline = createOutlineMaterial();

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
    addOutlineHull(mesh, shape, outline);
    joint.add(mesh);
    // 道具群組（例如高腳杯的啞鈴）不是關節，不收進 parts：標紅只標身體部位。
    parts[joint.name as JointName]?.push(mesh);
    return mesh;
  };

  /** 從關節拉到下一個關節的一節肢體（膠囊）。 */
  const segment = (joint: Object3D, name: string, to: Vector3, radius: number): Mesh =>
    part(joint, name, { kind: 'capsule', radius, height: to.length() }, 'limb', {
      position: to.clone().multiplyScalar(0.5),
      quaternion: new Quaternion().setFromUnitVectors(UP, to.clone().normalize()),
    });

  return { part, segment };
}

type Builder = ReturnType<typeof partBuilder>;

/** 沒有臉的頭，加一條紅頭帶，後腦勺打結、垂兩條帶尾。 */
function addHead({ part }: Builder, head: Object3D) {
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

/**
 * 一個啞鈴：握把沿 `rotation` 轉過的 y 軸（不給＝沿 y），兩片黃色片子在握把兩端。回傳握把與片子的網格。
 * 片子照它在握把哪一端命名：`<name>_plate_negx`、`_plate_posx`（沿 y 的就是 negy／posy），描邊殼跟著同名。
 */
function addDumbbell({ part }: Builder, holder: Object3D, name: string, center: Vector3, rotation?: Euler): Mesh[] {
  const axis = new Vector3(0, 1, 0).applyEuler(rotation ?? new Euler());
  const meshes = [
    part(holder, `${name}_handle`, { kind: 'cylinder', radius: 0.024, height: 0.24 }, 'handle', {
      position: center,
      rotation,
    }),
  ];
  for (const t of [-0.09, 0.09]) {
    const offset = axis.clone().multiplyScalar(t);
    meshes.push(
      part(holder, `${name}_plate_${axisLabel(offset)}`, { kind: 'cylinder', radius: 0.11, height: 0.05 }, 'plate', {
        position: center.clone().add(offset),
        rotation,
      }),
    );
  }
  return meshes;
}

/** 位移主要沿哪個軸、哪個方向：(-0.09, 0, 0) → negx。 */
function axisLabel(offset: Vector3): string {
  const components = [
    ['x', offset.x],
    ['y', offset.y],
    ['z', offset.z],
  ] as const;
  const [axis, value] = components.reduce((a, b) => (Math.abs(b[1]) > Math.abs(a[1]) ? b : a));
  return `${value < 0 ? 'neg' : 'pos'}${axis}`;
}

/** 手掌與啞鈴：掌心朝前握住，握把沿左右方向。回傳啞鈴的網格（手掌不算道具）。 */
function addHandWithDumbbell(builder: Builder, wrist: Object3D, prefix: SidePrefix): Mesh[] {
  const grip = new Vector3(0, -0.05, 0);
  builder.part(wrist, `${prefix}_hand`, { kind: 'sphere', radius: 0.075 }, 'limb', { position: grip });
  // 名稱沿用 ROY-661 的 <side>_dumbbell_handle／_plate_negx／_plate_posx。
  return addDumbbell(builder, wrist, `${prefix}_dumbbell`, grip, ALONG_X);
}

/** 高腳杯拿法的啞鈴：直立掛在 chest 前面（一個群組），預設藏起來。 */
function addGobletDumbbell(builder: Builder, chest: Object3D): Object3D {
  const holder = new Group();
  holder.name = 'goblet_dumbbell';
  holder.position.copy(GOBLET_CENTER);
  holder.visible = false;
  chest.add(holder);
  addDumbbell(builder, holder, 'goblet_dumbbell', new Vector3());
  return holder;
}

function addBody(joints: Record<JointName, Object3D>, builder: Builder): Record<PropSlot, Object3D[]> {
  const { part, segment } = builder;
  const props: Record<PropSlot, Object3D[]> = { left: [], right: [], goblet: [addGobletDumbbell(builder, joints.chest)] };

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
  addHead(builder, joints.head);

  for (const { prefix } of SIDES) {
    segment(joints[`${prefix}_shoulder`], `${prefix}_upper_arm`, REST_OFFSET[`${prefix}_elbow`], 0.062);
    segment(joints[`${prefix}_elbow`], `${prefix}_forearm`, REST_OFFSET[`${prefix}_wrist`], 0.056);
    props[prefix] = addHandWithDumbbell(builder, joints[`${prefix}_wrist`], prefix);
    segment(joints[`${prefix}_hip`], `${prefix}_thigh`, REST_OFFSET[`${prefix}_knee`], 0.072);
    segment(joints[`${prefix}_knee`], `${prefix}_shin`, REST_OFFSET[`${prefix}_ankle`], 0.064);
    // 腳掌朝前；腳踝離地 0.065、腳掌半徑 0.065，腳底剛好落在 y = 0（小腿半徑較小，不會穿出地面）。
    part(joints[`${prefix}_ankle`], `${prefix}_foot`, { kind: 'capsule', radius: FOOT.radius, height: FOOT.length }, 'limb', {
      position: new Vector3(0, 0, FOOT.centerZ),
      rotation: ALONG_Z,
    });
  }
  return props;
}

/** 建一個站著、兩手各拿一個啞鈴的 Q 版人偶。 */
export function createRig(): Rig {
  const root = new Group();
  root.name = 'figure';
  const joints = {} as Record<JointName, Object3D>;
  const parts = {} as Record<JointName, Mesh[]>;
  // JOINT_NAMES 的順序保證上一層先建好。
  for (const name of JOINT_NAMES) {
    parts[name] = [];
    const joint = new Object3D();
    joint.name = name;
    joint.position.copy(REST_OFFSET[name]);
    const parentName = JOINT_PARENT[name];
    (parentName === null ? root : joints[parentName]).add(joint);
    joints[name] = joint;
  }
  const materials = createToonMaterials();
  const props = addBody(joints, partBuilder(parts, materials));
  for (const mesh of Object.values(parts).flat()) mesh.userData.baseMaterial = mesh.material;
  return { root, joints, parts, materials, props };
}

/**
 * 照動作檔的 `prop` 顯示道具：`hands` 是哪隻手拿（both＝兩手各一個）；`grip: goblet`＝雙手在胸前捧一個直立啞鈴，
 * 手上的啞鈴都藏起來。null＝什麼都不拿。手掌一直都在。
 */
export function setProp(rig: Rig, prop: Motion['prop']): void {
  const goblet = prop?.grip === 'goblet';
  const shown: Record<PropSlot, boolean> = {
    goblet,
    left: !!prop && !goblet && prop.hands !== 'right',
    right: !!prop && !goblet && prop.hands !== 'left',
  };
  for (const slot of Object.keys(shown) as PropSlot[]) {
    for (const obj of rig.props[slot]) obj.visible = shown[slot];
  }
}

/** 把列到的關節自己的身體部位畫成紅色（描邊不變），其他的回到原本的顏色。 */
export function setHighlight(rig: Rig, highlighted: readonly JointName[]): void {
  const red = new Set(highlighted);
  for (const name of JOINT_NAMES) {
    for (const mesh of rig.parts[name]) {
      mesh.material = red.has(name) ? rig.materials.error : (mesh.userData.baseMaterial as Mesh['material']);
    }
  }
}
