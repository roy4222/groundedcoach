/// <reference types="node" />
// 這支測試要讀 repo 根目錄的動作檔（motions/），需要 Node 的型別。
import { readdirSync, readFileSync } from 'node:fs';
import { Mesh, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { PreviewEngine, type RendererLike } from './engine';
import type { JointName } from './joints';
import { type Motion, parseMotion } from './motion-format';
import { plantFeet } from './planting';
import { applyPose, poseToJointPositions } from './pose';
import { createRig, type Rig } from './rig';
import { sample } from './sampler';

// ROY-641：彎舉以外的四個動作檔，和「腳踩地」。

const MOTIONS_DIR = new URL('../../../../motions/', import.meta.url);
const MOTION_FILES = readdirSync(MOTIONS_DIR).filter((f) => f.endsWith('.json') && f !== 'motion.schema.json');
const motionText = (id: string) => readFileSync(new URL(`${id}.json`, MOTIONS_DIR), 'utf8');
const motion = (id: string): Motion => parseMotion(motionText(id));

/** 人偶全身約 2.2 單位高（rig.ts），當成 170 cm 的人換算：1 cm 約 0.013 單位。 */
const CM = 2.2 / 170;

// ── 量法 ────────────────────────────────────────────

/** 關節在人偶座標（rig.root 底下，不受朝向影響）的位置；matrixWorld 要先更新。 */
function inFigure(rig: Rig, name: JointName): Vector3 {
  return rig.root.worldToLocal(rig.joints[name].getWorldPosition(new Vector3()));
}

/** 站姿的腳踝：一個新人偶、什麼都不轉，自己量（不用 planting.ts 的值，免得同一個錯兩邊抵消）。 */
const STANCE = (() => {
  const rig = createRig();
  rig.root.updateMatrixWorld(true);
  const [left, right] = [inFigure(rig, 'left_ankle'), inFigure(rig, 'right_ankle')];
  return { ankleY: Math.min(left.y, right.y), mid: left.clone().add(right).multiplyScalar(0.5) };
})();

/** 腳離站姿多遠：較低那隻腳踝的高度差、兩腳踝中點的水平位移。 */
function feetDrift(rig: Rig): { height: number; slide: number } {
  rig.root.updateMatrixWorld(true);
  const [left, right] = [inFigure(rig, 'left_ankle'), inFigure(rig, 'right_ankle')];
  const mid = left.clone().add(right).multiplyScalar(0.5);
  return {
    height: Math.abs(Math.min(left.y, right.y) - STANCE.ankleY),
    slide: Math.hypot(mid.x - STANCE.mid.x, mid.z - STANCE.mid.z),
  };
}

class FakeRenderer implements RendererLike {
  loop: ((timestamp: number) => void) | null = null;
  setAnimationLoop(callback: ((timestamp: number) => void) | null) {
    this.loop = callback;
  }
  render() {}
  setPixelRatio() {}
  setSize() {}
  dispose() {}
}

/** 掛在假畫布上的引擎（不用真的 WebGL），畫面更新由測試照時間戳一張一張推。 */
function mountedEngine(m: Motion | null) {
  const doc = Object.assign(new EventTarget(), {
    visibilityState: 'visible',
    documentElement: { dataset: {} as Record<string, string> },
    defaultView: { devicePixelRatio: 1 },
  });
  const canvas = Object.assign(new EventTarget(), { ownerDocument: doc, clientWidth: 240, clientHeight: 240, style: {} });
  const renderer = new FakeRenderer();
  const engine = new PreviewEngine({ spinSpeed: 0, createRenderer: () => renderer });
  engine.setMotion(m);
  engine.mount(canvas as unknown as HTMLCanvasElement);
  return { engine, renderer };
}

/** 照每秒 60 張播完整整一個循環，每畫一張就量一次腳；回傳每張的進度與兩個差距。 */
function driftOverOneLoop(m: Motion) {
  const { engine, renderer } = mountedEngine(m);
  const frames = Math.round(m.loop_sec * 60);
  const out: { phase: number; height: number; slide: number }[] = [];
  for (let i = 0; i <= frames; i++) {
    renderer.loop?.(i * (1000 / 60));
    out.push({ phase: engine.phase, ...feetDrift(engine.rig) });
  }
  return out;
}

/** 網格自己（不含子物件）每個頂點在世界座標的最低高度；matrixWorld 要先更新。 */
function lowestVertexY(mesh: Mesh): number {
  const position = mesh.geometry.getAttribute('position');
  const v = new Vector3();
  let min = Number.POSITIVE_INFINITY;
  for (let i = 0; i < position.count; i++) min = Math.min(min, v.fromBufferAttribute(position, i).applyMatrix4(mesh.matrixWorld).y);
  return min;
}

/** 三點在中間那點的夾角（度）。 */
function angleAt(a: Vector3, b: Vector3, c: Vector3): number {
  return (a.clone().sub(b).angleTo(c.clone().sub(b)) * 180) / Math.PI;
}

/** 軀幹傾角：兩髖中點到兩肩中點的線和垂直線的夾角（度），從側面看（丟掉左右 x），跟 Spec 的「軀幹傾角」同義。 */
function trunkTilt(p: Record<JointName, Vector3>): number {
  const mid = (a: JointName, b: JointName) => p[a].clone().add(p[b]).multiplyScalar(0.5);
  const v = mid('left_shoulder', 'right_shoulder').sub(mid('left_hip', 'right_hip'));
  return (Math.atan2(Math.abs(v.z), v.y) * 180) / Math.PI;
}

// ── 測試 ────────────────────────────────────────────

describe('動作檔：五個動作都有', () => {
  it('motions/ 有彎舉、肩推、側平舉、高腳杯深蹲、划船，id 跟後端動作資料夾同名，常見錯誤版這次留空', () => {
    const ids = MOTION_FILES.map((f) => f.replace(/\.json$/, '')).sort();
    expect(ids).toEqual(['bent_over_row', 'bicep_curl', 'goblet_squat', 'lateral_raise', 'shoulder_press']);
    const backend = new URL('../../../groundedcoach/exercises/', import.meta.url);
    for (const id of ids) expect(readdirSync(new URL(`${id}/`, backend)), id).toContain('rules.json');
    for (const id of ids.filter((id) => id !== 'bicep_curl')) expect(motion(id).errors, id).toEqual([]);
  });
});

describe('腳踩地：每個動作整個循環，較低那隻腳踝都在站姿高度（差 < 1 cm）', () => {
  for (const file of MOTION_FILES) {
    const id = file.replace(/\.json$/, '');
    it(id, () => {
      const drift = driftOverOneLoop(motion(id));
      // 真的播過整個循環：進度從 0 走到最深的 0.5、再繞回 0
      expect(drift.some((d) => Math.abs(d.phase - 0.5) < 1e-9)).toBe(true);
      expect(drift.at(-1)?.phase).toBeLessThan(0.02);
      const worst = drift.reduce((a, b) => (b.height > a.height ? b : a));
      const worstSlide = Math.max(...drift.map((d) => d.slide));
      console.log(
        `${id}：${drift.length} 張，腳踝高度最大差 ${(worst.height / CM).toFixed(4)} cm（進度 ${worst.phase.toFixed(3)}），` +
          `兩腳踝中點最大水平位移 ${(worstSlide / CM).toFixed(4)} cm`,
      );
      expect(worst.height).toBeLessThan(1 * CM);
      // 腳也不前後滑：蹲下時是屁股往後，不是腳往前
      expect(worstSlide).toBeLessThan(1 * CM);
    });
  }

  it('整個循環沒有東西穿進地板：看得到的身體部位和啞鈴最低點都不低於腳底（y = 0）', () => {
    for (const file of MOTION_FILES) {
      const m = parseMotion(readFileSync(new URL(file, MOTIONS_DIR), 'utf8'));
      const { engine, renderer } = mountedEngine(m);
      let lowest = { y: Number.POSITIVE_INFINITY, name: '', phase: 0 };
      for (let i = 0; i <= 40; i++) {
        renderer.loop?.(i * ((m.loop_sec * 1000) / 40));
        engine.rig.root.updateMatrixWorld(true);
        engine.rig.root.traverseVisible((obj) => {
          // 描邊殼本來就比本體大一圈（腳底的描邊在 y = -0.03），不算
          if (!(obj instanceof Mesh) || obj.name.endsWith('_outline')) return;
          const y = lowestVertexY(obj);
          if (y < lowest.y) lowest = { y, name: obj.name, phase: engine.phase };
        });
      }
      console.log(`${m.id}：最低點 y = ${lowest.y.toFixed(4)}（${lowest.name}，進度 ${lowest.phase.toFixed(3)}）`);
      expect(lowest.y, `${m.id} 的 ${lowest.name}`).toBeGreaterThan(-0.005);
    }
  });

  it('對照：不做腳踩地，高腳杯深蹲蹲到底時腳離地遠超過 1 cm（這條量法抓得到浮起來）', () => {
    const rig = createRig();
    applyPose(rig, sample(motion('goblet_squat'), 0.5));
    const { height } = feetDrift(rig);
    console.log(`不做腳踩地：高腳杯深蹲進度 0.5 腳踝離站姿 ${(height / CM).toFixed(1)} cm`);
    expect(height).toBeGreaterThan(10 * CM);
  });

  it('站姿從休息姿勢量，不是第一幀：划船第一幀膝蓋就彎了，拿它當標準的話腳會浮起來超過 1 cm', () => {
    const row = motion('bent_over_row');
    const rig = createRig();
    applyPose(rig, sample(row, 0));
    // 第一幀不做腳踩地的腳踝高度跟站姿差超過 1 cm：要是拿第一幀當站姿，整個循環都會差這麼多
    expect(feetDrift(rig).height).toBeGreaterThan(1 * CM);
    // 引擎畫出來的第一張（進度 0）腳踝就在站姿高度
    const { engine, renderer } = mountedEngine(row);
    renderer.loop?.(0);
    expect(engine.phase).toBe(0);
    expect(feetDrift(engine.rig).height).toBeLessThan(1e-9);
  });

  it('plantFeet 重複呼叫不會越移越多；不動腳的彎舉完全不移', () => {
    const rig = createRig();
    applyPose(rig, sample(motion('goblet_squat'), 0.5));
    const first = plantFeet(rig).clone();
    const again = plantFeet(rig);
    expect(again.distanceTo(first)).toBeLessThan(1e-12);
    expect(first.y).toBeLessThan(-0.3); // 蹲下：整個身體往下

    applyPose(rig, sample(motion('bicep_curl'), 0.5));
    expect(plantFeet(rig).length()).toBeLessThan(1e-12);
  });

  it('poseToJointPositions（標準姿勢疊圖用）也做過腳踩地：深蹲到底腳踝還在站姿高度', () => {
    const bottom = poseToJointPositions(motion('goblet_squat'), 0.5);
    expect(Math.abs(Math.min(bottom.left_ankle.y, bottom.right_ankle.y) - STANCE.ankleY)).toBeLessThan(1e-9);
  });
});

describe('示範版不犯規：起點、到位的角度照 Spec「每個動作的完整設定」的門檻', () => {
  const at = (id: string, phase: number) => poseToJointPositions(motion(id), phase);
  const sides = ['left', 'right'] as const;

  it('肩推：起點肘 < 100°（放到肩高），到位肘 > 125°（推到頂）', () => {
    const [start, top] = [at('shoulder_press', 0), at('shoulder_press', 0.5)];
    for (const s of sides) {
      const elbow = (p: typeof start) => angleAt(p[`${s}_shoulder`], p[`${s}_elbow`], p[`${s}_wrist`]);
      console.log(`肩推 ${s}：肘 ${elbow(start).toFixed(1)}° → ${elbow(top).toFixed(1)}°`);
      expect(elbow(start)).toBeLessThan(100);
      expect(elbow(top)).toBeGreaterThan(125);
    }
  });

  // 外展＝上臂和軀幹線（兩肩中點往兩髖中點）的夾角。Q 版人偶肩寬、髖窄，同側髖–肩–肘量會多出約 17°（手垂著就 30°），
  // 真人的髖大致在肩正下方，所以這裡用軀幹線代替同側的髖。
  it('側平舉：到位外展在 75°–110°（舉到肩高、不舉過高），起點手垂著（外展 < 30°）', () => {
    const [start, top] = [at('lateral_raise', 0), at('lateral_raise', 0.5)];
    for (const s of sides) {
      const abduction = (p: typeof start) => {
        const down = p.left_hip.clone().add(p.right_hip).sub(p.left_shoulder).sub(p.right_shoulder);
        return (p[`${s}_elbow`].clone().sub(p[`${s}_shoulder`]).angleTo(down) * 180) / Math.PI;
      };
      console.log(`側平舉 ${s}：外展 ${abduction(start).toFixed(1)}° → ${abduction(top).toFixed(1)}°`);
      expect(abduction(start)).toBeLessThan(30);
      expect(abduction(top)).toBeGreaterThan(75);
      expect(abduction(top)).toBeLessThan(110);
    }
  });

  it('高腳杯深蹲：起點膝 > 150°（站直），到位膝 < 100°（蹲夠深），軀幹傾角始終 < 45°（上身不前傾）', () => {
    const [start, bottom] = [at('goblet_squat', 0), at('goblet_squat', 0.5)];
    for (const s of sides) {
      const knee = (p: typeof start) => angleAt(p[`${s}_hip`], p[`${s}_knee`], p[`${s}_ankle`]);
      console.log(`高腳杯深蹲 ${s}：膝 ${knee(start).toFixed(1)}° → ${knee(bottom).toFixed(1)}°`);
      expect(knee(start)).toBeGreaterThan(150);
      expect(knee(bottom)).toBeLessThan(100);
    }
    const tilts = Array.from({ length: 21 }, (_, i) => trunkTilt(at('goblet_squat', i / 20)));
    console.log(`高腳杯深蹲：軀幹傾角最大 ${Math.max(...tilts).toFixed(1)}°`);
    expect(Math.max(...tilts)).toBeLessThan(45);
  });

  it('划船：起點肘 > 140°（手垂直），到位肘 < 100°（拉到位）；軀幹傾角 ≥ 50°（後端 torso_upright 在 < 45° 時判上身太直）且不晃', () => {
    const [start, top] = [at('bent_over_row', 0), at('bent_over_row', 0.5)];
    for (const s of sides) {
      const elbow = (p: typeof start) => angleAt(p[`${s}_shoulder`], p[`${s}_elbow`], p[`${s}_wrist`]);
      console.log(`划船 ${s}：肘 ${elbow(start).toFixed(1)}° → ${elbow(top).toFixed(1)}°`);
      expect(elbow(start)).toBeGreaterThan(140);
      expect(elbow(top)).toBeLessThan(100);
    }
    const tilts = Array.from({ length: 21 }, (_, i) => trunkTilt(at('bent_over_row', i / 20)));
    console.log(`划船：軀幹傾角 ${Math.min(...tilts).toFixed(1)}°–${Math.max(...tilts).toFixed(1)}°`);
    expect(Math.min(...tilts)).toBeGreaterThanOrEqual(50);
    expect(Math.max(...tilts) - Math.min(...tilts)).toBeLessThan(1);
  });
});

describe('道具：高腳杯深蹲雙手捧一個啞鈴，其他動作兩手各一個', () => {
  const visible = (meshes: { visible: boolean }[]) => meshes.map((m) => m.visible);

  it('高腳杯深蹲：兩手的啞鈴藏起來，胸前那個出現，整個循環都夾在兩手掌心之間（中點正下方約 0.1）', () => {
    const squat = motion('goblet_squat');
    const { engine, renderer } = mountedEngine(squat);
    const { left, right, goblet } = engine.rig.dumbbells;
    expect([...visible(left), ...visible(right)].every((v) => !v)).toBe(true);
    expect(goblet.visible).toBe(true);
    for (let i = 0; i <= 12; i++) {
      renderer.loop?.(i * ((squat.loop_sec * 1000) / 12));
      engine.rig.root.updateMatrixWorld(true);
      const palm = (side: 'left' | 'right') =>
        engine.rig.joints[`${side}_wrist`].localToWorld(new Vector3(0, -0.05, 0));
      const mid = palm('left').add(palm('right')).multiplyScalar(0.5);
      const center = goblet.getWorldPosition(new Vector3());
      expect(center.distanceTo(mid), `進度 ${engine.phase.toFixed(2)}`).toBeLessThan(0.12);
      expect(center.y).toBeLessThan(mid.y);
      // 兩手掌心靠在一起捧著（不是各自拿一個分開的）
      expect(palm('left').distanceTo(palm('right'))).toBeLessThan(0.25);
    }
  });

  it('其他動作兩手各一個、胸前那個藏著；回到沒有動作也是兩手各一個', () => {
    for (const id of ['bicep_curl', 'shoulder_press', 'lateral_raise', 'bent_over_row']) {
      const { engine } = mountedEngine(motion(id));
      const { left, right, goblet } = engine.rig.dumbbells;
      expect([...visible(left), ...visible(right)].every(Boolean), id).toBe(true);
      expect(goblet.visible, id).toBe(false);
    }
    const { engine } = mountedEngine(motion('goblet_squat'));
    engine.setMotion(null);
    expect(engine.rig.dumbbells.left.every((m) => m.visible)).toBe(true);
    expect(engine.rig.dumbbells.goblet.visible).toBe(false);
  });

  it('格式：grip 可以寫 goblet，但只能配 hands: both（一個啞鈴兩手捧）', () => {
    const one = JSON.parse(motionText('goblet_squat'));
    one.prop.hands = 'left';
    expect(() => parseMotion(JSON.stringify(one))).toThrow(/goblet/);
  });
});
