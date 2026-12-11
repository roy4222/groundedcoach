/// <reference types="node" />
// 這支測試要讀 repo 檔名（git ls-files），需要 Node 的型別。
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  BackSide,
  Box3,
  type Material,
  Mesh,
  type MeshBasicMaterial,
  type Object3D,
  Vector3,
} from 'three';
import { JOINT_NAMES, JOINT_PARENT } from './joints';
import { createRig } from './rig';

describe('createRig 的關節表', () => {
  it('關節名稱清單等於 joints.ts', () => {
    const { joints } = createRig();
    expect(Object.keys(joints).sort()).toEqual([...JOINT_NAMES].sort());
  });

  it('每個關節掛在 JOINT_PARENT 指定的上一層，pelvis 掛在根節點', () => {
    const { root, joints } = createRig();
    for (const name of JOINT_NAMES) {
      const parentName = JOINT_PARENT[name];
      const expected = parentName === null ? root : joints[parentName];
      expect(joints[name].parent, name).toBe(expected);
      expect(joints[name].name).toBe(name);
    }
  });
});

/** 人偶上所有網格，分成本體（畫正面）與描邊殼（只畫背面）。 */
function meshesOf(root: Object3D) {
  const fills: Mesh[] = [];
  const hulls: Mesh[] = [];
  root.traverse((obj) => {
    if (!(obj instanceof Mesh)) return;
    const material = obj.material as Material;
    (material.side === BackSide ? hulls : fills).push(obj);
  });
  return { fills, hulls };
}

function boundingRadius(mesh: Mesh): number {
  mesh.geometry.computeBoundingSphere();
  return mesh.geometry.boundingSphere?.radius ?? 0;
}

/** 只算網格自己的幾何（不含子物件，例如描邊殼）在世界座標的外框。 */
function ownWorldBox(mesh: Mesh): Box3 {
  mesh.geometry.computeBoundingBox();
  return new Box3().copy(mesh.geometry.boundingBox ?? new Box3()).applyMatrix4(mesh.matrixWorld);
}

function worldCenter(obj: Object3D): Vector3 {
  obj.updateWorldMatrix(true, true);
  const box = new Box3().setFromObject(obj);
  expect(box.isEmpty(), `${obj.name} 底下沒有身體部位`).toBe(false);
  return box.getCenter(new Vector3());
}

describe('createRig 的身體部位與描邊', () => {
  it('腳底剛好站在 y = 0', () => {
    const { root } = createRig();
    root.updateMatrixWorld(true);
    const body = new Box3();
    for (const fill of meshesOf(root).fills) body.union(ownWorldBox(fill));
    expect(body.min.y).toBeCloseTo(0, 3);
  });

  it('轉左手肘：左手的啞鈴往前往上抬，右手不動', () => {
    const { root, joints } = createRig();
    const left0 = worldCenter(joints.left_wrist);
    const right0 = worldCenter(joints.right_wrist);

    joints.left_elbow.rotation.x = -Math.PI / 2; // 前臂從下垂轉到朝前水平
    root.updateMatrixWorld(true);
    const left1 = worldCenter(joints.left_wrist);
    const right1 = worldCenter(joints.right_wrist);

    // 前臂長 0.3：手腕往上、往前各移動約 0.3。
    expect(left1.y - left0.y).toBeGreaterThan(0.25);
    expect(left1.z - left0.z).toBeGreaterThan(0.25);
    expect(right1.distanceTo(right0)).toBeLessThan(1e-9);
  });

  it('每個部位都有描邊殼：同一個位置、同型幾何、比本體大一點、只畫背面、黑色', () => {
    const { root } = createRig();
    root.updateMatrixWorld(true);
    const { fills, hulls } = meshesOf(root);
    expect(fills.length).toBeGreaterThan(0);
    expect(hulls).toHaveLength(fills.length);
    for (const fill of fills) {
      const hull = hulls.find(
        (h) => h.geometry.type === fill.geometry.type && h.matrixWorld.equals(fill.matrixWorld),
      );
      expect(hull, `${fill.name} 沒有描邊殼`).toBeDefined();
      if (!hull) continue;
      expect(boundingRadius(hull)).toBeGreaterThan(boundingRadius(fill));
      const { l } = (hull.material as MeshBasicMaterial).color.getHSL({ h: 0, s: 0, l: 0 });
      expect(l, `${fill.name} 的描邊不夠黑`).toBeLessThan(0.1);
    }
  });
});

/** 外部 3D 模型檔的副檔名。人偶全部用程式裡的基本幾何自製，repo 裡不該有這些檔。 */
const MODEL_FILE = /\.(glb|gltf|fbx|obj|dae|3ds|blend|vrm|usd|usdz|stl|ply)$/i;

function modelFiles(paths: readonly string[]): string[] {
  return paths.filter((p) => MODEL_FILE.test(p));
}

/** repo 裡所有的檔名：已追蹤的＋還沒加進 git、但沒被忽略的。 */
function repoFiles(): string[] {
  const here = fileURLToPath(new URL('.', import.meta.url));
  const git = (args: string[], cwd: string) => execFileSync('git', args, { cwd, encoding: 'utf8' });
  const top = git(['rev-parse', '--show-toplevel'], here).trim();
  return git(['ls-files', '-z', '--cached', '--others', '--exclude-standard'], top)
    .split('\0')
    .filter(Boolean);
}

describe('不載外部模型檔', () => {
  it('假的 .glb 檔名會被擋', () => {
    expect(modelFiles(['src/web/public/figure.glb', 'docs/x.GLTF', 'src/web/src/preview/rig.ts'])).toEqual([
      'src/web/public/figure.glb',
      'docs/x.GLTF',
    ]);
  });

  it('repo 裡的模型檔清單是 0 個', () => {
    const files = repoFiles();
    expect(files.length).toBeGreaterThan(0);
    expect(modelFiles(files)).toEqual([]);
  });
});
