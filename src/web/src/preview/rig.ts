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
  /** 啞鈴：兩手各一個（握把加片子），和高腳杯深蹲雙手捧在胸前的那一個（掛在 chest，預設藏起來）。用 setProp 切。 */
  dumbbells: { left: Mesh[]; right: Mesh[]; goblet: Group };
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
type SidePrefix = (typeof SIDES)[number]['prefix'];

const UP = new Vector3(0, 1, 0);
/** 讓沿 y 軸的膠囊／圓柱改成沿 x 軸（左右）。 */
const ALONG_X = new Euler(0, 0, Math.PI / 2);
/** 讓沿 y 軸的膠囊／圓柱改成沿 z 軸（前後）。 */
const ALONG_Z = new Euler(Math.PI / 2, 0, 0);

const HEAD_RADIUS = 0.3;
const HEAD_CENTER = new Vector3(0, 0.3, 0);
/** 手掌中心（啞鈴握把）在手腕關節底下的位置。 */
const GRIP = new Vector3(0, -0.05, 0);
/** 啞鈴的尺寸：握把、片子，以及片子離握把中心多遠。 */
const HANDLE = { kind: 'cylinder', radius: 0.024, height: 0.24 } as const;
const PLATE = { kind: 'cylinder', radius: 0.11, height: 0.05 } as const;
const PLATE_OFFSET = 0.09;
/** 高腳杯握法：上面那片在兩手之間、被手掌從下面托著，所以啞鈴中心比兩手中點低這麼多。 */
const GOBLET_DROP = 0.1;

interface Placement {
  position?: Vector3;
  rotation?: Euler;
  quaternion?: Quaternion;
  scale?: Vector3;
}

/** 掛身體部位的小工具：每個部位都是卡通材質的本體＋一個描邊殼。整個人偶共用一組材質。 */
function partBuilder(parts: Record<JointName, Mesh[]>, materials: ToonMaterials) {
  const outline = createOutlineMaterial();

  /** 掛在 `joint` 底下；`joint` 是關節才記進 parts（啞鈴這種道具掛在別的節點，不算身體部位）。 */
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
    if (Object.hasOwn(parts, joint.name)) parts[joint.name as JointName].push(mesh);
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

/** 一個啞鈴（握把加兩片），掛在 `parent` 底下、中心在 `center`，握把沿 `along` 轉過去的方向（不給＝沿 y）。 */
function addDumbbell({ part }: Builder, parent: Object3D, prefix: string, center: Vector3, along?: Euler): Mesh[] {
  const axis = new Vector3(0, 1, 0).applyEuler(along ?? new Euler());
  const meshes = [part(parent, `${prefix}_dumbbell_handle`, HANDLE, 'handle', { position: center, rotation: along })];
  for (const sign of [-1, 1]) {
    const name = `${prefix}_dumbbell_plate_${sign < 0 ? 'neg' : 'pos'}`;
    const position = center.clone().addScaledVector(axis, PLATE_OFFSET * sign);
    meshes.push(part(parent, name, PLATE, 'plate', { position, rotation: along }));
  }
  return meshes;
}

/** 手掌與啞鈴：掌心朝前握住，握把沿左右方向，兩片黃色片子。回傳啞鈴的網格（不含手掌）。 */
function addHandWithDumbbell(builder: Builder, wrist: Object3D, prefix: SidePrefix): Mesh[] {
  builder.part(wrist, `${prefix}_hand`, { kind: 'sphere', radius: 0.075 }, 'limb', { position: GRIP });
  return addDumbbell(builder, wrist, prefix, GRIP, ALONG_X);
}

function addBody(joints: Record<JointName, Object3D>, builder: Builder): Rig['dumbbells'] {
  const { part, segment } = builder;
  const hands = { left: [] as Mesh[], right: [] as Mesh[] };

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
    hands[prefix] = addHandWithDumbbell(builder, joints[`${prefix}_wrist`], prefix);
    segment(joints[`${prefix}_hip`], `${prefix}_thigh`, REST_OFFSET[`${prefix}_knee`], 0.072);
    segment(joints[`${prefix}_knee`], `${prefix}_shin`, REST_OFFSET[`${prefix}_ankle`], 0.064);
    // 腳掌朝前；腳踝離地 0.065、腳掌半徑 0.065，腳底剛好落在 y = 0（小腿半徑較小，不會穿出地面）。
    part(joints[`${prefix}_ankle`], `${prefix}_foot`, { kind: 'capsule', radius: 0.065, height: 0.1 }, 'limb', {
      position: new Vector3(0, 0, 0.05),
      rotation: ALONG_Z,
    });
  }

  // 高腳杯深蹲的啞鈴：一個、直立（握把沿上下），掛在胸口前面；位置每次擺完姿勢由 placeGoblet 移到兩手之間。
  const goblet = new Group();
  goblet.name = 'goblet_dumbbell';
  goblet.position.set(0, -0.1, 0.36);
  goblet.visible = false;
  joints.chest.add(goblet);
  addDumbbell(builder, goblet, 'goblet', new Vector3());
  return { ...hands, goblet };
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
  const dumbbells = addBody(joints, partBuilder(parts, materials));
  for (const mesh of Object.values(parts).flat()) mesh.userData.baseMaterial = mesh.material;
  return { root, joints, parts, materials, dumbbells };
}

/**
 * 照動作檔的 `prop` 換啞鈴：`hands` 是哪幾隻手各拿一個；`grip: goblet` 是雙手在胸前捧一個直立的啞鈴（兩手的都藏起來）。
 * null＝空手。人偶剛建好時是兩手各一個。
 */
export function setProp(rig: Rig, prop: Motion['prop']): void {
  const goblet = prop?.grip === 'goblet';
  const inHand = (side: SidePrefix) => prop !== null && !goblet && (prop.hands === 'both' || prop.hands === side);
  for (const { prefix } of SIDES) {
    for (const mesh of rig.dumbbells[prefix]) mesh.visible = inHand(prefix);
  }
  rig.dumbbells.goblet.visible = goblet;
}

/**
 * 高腳杯的啞鈴跟著手走：放在兩手掌心中點的正下方（胸口座標的上下），上面那片夾在兩手之間。
 * 每次擺完姿勢呼叫；啞鈴藏著時不做事。
 */
export function placeGoblet(rig: Rig): void {
  const goblet = rig.dumbbells.goblet;
  if (!goblet.visible) return;
  const chest = rig.joints.chest;
  chest.updateWorldMatrix(true, true);
  const palm = (side: SidePrefix) => chest.worldToLocal(rig.joints[`${side}_wrist`].localToWorld(GRIP.clone()));
  goblet.position.copy(palm('left').add(palm('right')).multiplyScalar(0.5));
  goblet.position.y -= GOBLET_DROP;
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
