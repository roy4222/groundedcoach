/// <reference types="node" />
// 這支測試要讀 repo 根目錄的動作檔（motions/）與後端規則（src/groundedcoach/exercises/），需要 Node 的型別。
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { MAX_FRAME_DT, RADIANS_PER_PX } from './controls';
import { PreviewEngine, type RendererLike } from './engine';
import { pickError } from './errors';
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

// ── 播放引擎（不用真的 WebGL：畫面更新由測試照時間戳一張一張推） ──

class FakeRenderer implements RendererLike {
  loop: ((timestamp: number) => void) | null = null;
  renders = 0;
  setAnimationLoop(callback: ((timestamp: number) => void) | null) {
    this.loop = callback;
  }
  render() {
    this.renders += 1;
  }
  setPixelRatio() {}
  setSize() {}
  dispose() {}
}

/** 假的畫布：可以控制「在不在視窗裡」（IntersectionObserver）與「分頁有沒有被藏起來」。 */
function fakePage() {
  let report: ((entries: { isIntersecting: boolean }[]) => void) | null = null;
  class FakeIntersectionObserver {
    constructor(callback: typeof report) {
      report = callback;
    }
    observe() {}
    disconnect() {
      report = null;
    }
  }
  const doc = Object.assign(new EventTarget(), {
    visibilityState: 'visible' as DocumentVisibilityState,
    documentElement: { dataset: {} as Record<string, string> },
    defaultView: { IntersectionObserver: FakeIntersectionObserver, devicePixelRatio: 2 },
  });
  const canvas = Object.assign(new EventTarget(), {
    ownerDocument: doc,
    clientWidth: 240,
    clientHeight: 240,
    style: {} as Record<string, string>,
  });
  return {
    canvas: canvas as unknown as HTMLCanvasElement,
    doc,
    setInView(inView: boolean) {
      report?.([{ isIntersecting: inView }]);
    },
    setHidden(hidden: boolean) {
      doc.visibilityState = hidden ? 'hidden' : 'visible';
      doc.dispatchEvent(new Event('visibilitychange'));
    },
  };
}

function mountedEngine(motion: Motion | null = curl()) {
  const page = fakePage();
  const renderer = new FakeRenderer();
  const engine = new PreviewEngine({ spinSpeed: 0, createRenderer: () => renderer });
  engine.setMotion(motion);
  engine.mount(page.canvas);
  return { engine, renderer, page };
}

/** 照每秒 hz 次的節奏推 seconds 秒，回傳統計。 */
function runAt(hz: number, seconds: number) {
  const { engine, renderer } = mountedEngine();
  const step = 1000 / hz;
  for (let i = 0; i <= seconds * hz; i++) renderer.loop?.(5000 + i * step);
  return engine.getStats();
}

describe('照時間播放，不照畫格數', () => {
  it('模擬每秒 30 次與 60 次更新：一個循環的秒數差小於 5%，也都接近動作檔的 loop_sec', () => {
    const loopSec = curl().loop_sec;
    const at30 = runAt(30, 13);
    const at60 = runAt(60, 13);
    console.log(
      `loop_sec=${loopSec}  30Hz: ${at30.loopSec?.toFixed(4)} 秒/循環（${at30.loops} 次、${at30.avgFps.toFixed(1)} fps）` +
        `  60Hz: ${at60.loopSec?.toFixed(4)} 秒/循環（${at60.loops} 次、${at60.avgFps.toFixed(1)} fps）`,
    );
    expect(at30.loops).toBeGreaterThanOrEqual(4);
    expect(at60.loops).toBeGreaterThanOrEqual(4);
    expect(at30.avgFps).toBeCloseTo(30, 0);
    expect(at60.avgFps).toBeCloseTo(60, 0);
    const [s30, s60] = [at30.loopSec ?? Number.NaN, at60.loopSec ?? Number.NaN];
    expect(Math.abs(s30 - s60) / s60).toBeLessThan(0.05);
    expect(Math.abs(s30 - loopSec) / loopSec).toBeLessThan(0.05);
    expect(Math.abs(s60 - loopSec) / loopSec).toBeLessThan(0.05);
  });

  it('同樣過 1.5 秒，30 次與 60 次更新都走到進度 0.5（每下 3 秒）', () => {
    for (const hz of [30, 60]) {
      const { engine, renderer } = mountedEngine();
      for (let i = 0; i <= 1.5 * hz; i++) renderer.loop?.(i * (1000 / hz));
      expect(engine.phase, `${hz} Hz`).toBeCloseTo(0.5, 6);
    }
  });

  it('setTempo 改每下秒數（給之後跟著本人節奏用），null 回到動作檔的 loop_sec', () => {
    const { engine, renderer } = mountedEngine();
    engine.setTempo(2);
    for (let i = 0; i <= 60; i++) renderer.loop?.(i * (1000 / 60));
    expect(engine.phase).toBeCloseTo(0.5, 6);
    engine.setTempo(null);
    engine.seek(0);
    for (let i = 61; i <= 120; i++) renderer.loop?.(i * (1000 / 60));
    expect(engine.phase).toBeCloseTo(1 / 3, 6);
  });

  it(`卡頓一大下（例如 5 秒沒更新）只算 ${MAX_FRAME_DT} 秒，不會一次跳好幾下`, () => {
    const { engine, renderer } = mountedEngine();
    renderer.loop?.(0);
    renderer.loop?.(5000);
    expect(engine.phase).toBeCloseTo(MAX_FRAME_DT / curl().loop_sec, 6);
  });
});

describe('看不到就停', () => {
  it('畫布離開視窗：停止更新（不再畫）；回到視窗接著跑，進度不跳', () => {
    const { engine, renderer, page } = mountedEngine();
    renderer.loop?.(0);
    renderer.loop?.(16);
    expect(engine.isLooping).toBe(true);

    page.setInView(false);
    expect(engine.isLooping).toBe(false);
    expect(renderer.loop).toBeNull();
    const phase = engine.phase;
    const renders = renderer.renders;

    page.setInView(true);
    expect(renderer.loop).not.toBeNull();
    renderer.loop?.(60_000); // 離開了一分鐘：第一張不算經過時間
    renderer.loop?.(60_016);
    expect(engine.phase - phase).toBeCloseTo(0.016 / curl().loop_sec, 6);
    expect(renderer.renders).toBe(renders + 2);
  });

  it('分頁被藏起來：停止更新；切回來再跑', () => {
    const { engine, renderer, page } = mountedEngine();
    page.setHidden(true);
    expect(engine.isLooping).toBe(false);
    expect(renderer.loop).toBeNull();
    page.setHidden(false);
    expect(engine.isLooping).toBe(true);
  });

  it('看不到時就算切模式、拖曳也不畫；暫停時不跑迴圈，只補畫一張', () => {
    const { engine, renderer, page } = mountedEngine();
    page.setInView(false);
    const renders = renderer.renders;
    engine.setMode('error');
    engine.rotateBy(0.5);
    expect(renderer.renders).toBe(renders);

    page.setInView(true);
    engine.pause();
    expect(engine.isLooping).toBe(false);
    const paused = renderer.renders;
    engine.rotateBy(0.5);
    expect(renderer.renders).toBe(paused + 1);
    engine.play();
    expect(engine.isLooping).toBe(true);
  });
});

describe('模式與標紅', () => {
  it('error 模式：上臂換成紅色材質、描邊不變；切回 demo 換回原本的顏色', () => {
    const { engine } = mountedEngine();
    const upperArm = engine.rig.parts.left_shoulder[0];
    const original = upperArm.material;
    engine.setMode('error', 'upper_arm_swing');
    expect(engine.activeError?.rule_id).toBe('upper_arm_swing');
    for (const side of ['left', 'right'] as const) {
      for (const mesh of engine.rig.parts[`${side}_shoulder`]) expect(mesh.material).toBe(engine.rig.materials.error);
    }
    expect(engine.rig.parts.left_elbow[0].material).toBe(original);
    engine.setMode('demo');
    expect(upperArm.material).toBe(original);
  });

  it('挑錯誤版：只給 ruleId 只比 rule_id（不被同名的 errors[].id 搶走）；給 errorId 先比 id 再比 rule_id', () => {
    const base = curl().errors[0];
    // 第一個的 id 剛好跟第二個的 rule_id 同名：動作說明頁傳 ruleId=upper_arm_swing 要挑到第二個
    const motion = {
      errors: [
        { ...base, id: 'upper_arm_swing', rule_id: 'elbow_flare' },
        { ...base, id: 'swing', rule_id: 'upper_arm_swing' },
      ],
    };
    expect(pickError(motion, undefined, 'upper_arm_swing')?.id).toBe('swing');
    expect(pickError(motion, undefined, 'trunk_swing')).toBeNull();
    expect(pickError(motion, 'upper_arm_swing')?.id).toBe('upper_arm_swing');
    expect(pickError(motion, 'elbow_flare', 'upper_arm_swing')?.id).toBe('upper_arm_swing');
    expect(pickError(motion)?.id).toBe('upper_arm_swing');
    expect(pickError({ errors: [] })).toBeNull();
  });

  it('沒有的錯誤版丟錯；沒有動作時不能切錯誤版', () => {
    expect(() => mountedEngine().engine.setMode('error', 'fake_rule_for_test')).toThrow(/fake_rule_for_test/);
    expect(() => mountedEngine(null).engine.setMode('error')).toThrow();
  });
});

describe('水平拖曳轉視角', () => {
  const pointer = (type: string, clientX: number) =>
    Object.assign(new Event(type), { pointerId: 1, pointerType: 'touch', button: 0, clientX });

  it('畫布設 touch-action: pan-y（直向滑動留給頁面捲動）', () => {
    expect(mountedEngine().page.canvas.style.touchAction).toBe('pan-y');
  });

  it('橫向拖 100 px 轉 1 弧度、算拖曳；只點一下不轉、不算拖曳', () => {
    const { engine, page } = mountedEngine();
    const yaw = engine.yaw;
    page.canvas.dispatchEvent(pointer('pointerdown', 0));
    page.canvas.dispatchEvent(pointer('pointermove', 100));
    page.canvas.dispatchEvent(pointer('pointerup', 100));
    expect(engine.yaw - yaw).toBeCloseTo(100 * RADIANS_PER_PX, 6);
    expect(engine.wasDrag()).toBe(true);

    page.canvas.dispatchEvent(pointer('pointerdown', 50));
    page.canvas.dispatchEvent(pointer('pointermove', 52));
    page.canvas.dispatchEvent(pointer('pointerup', 52));
    expect(engine.yaw - yaw).toBeCloseTo(100 * RADIANS_PER_PX, 6);
    expect(engine.wasDrag()).toBe(false);
  });
});

describe('dispose', () => {
  it('只開一個畫面：<html data-preview-engines> 掛上時 +1、dispose 後回 0，迴圈停掉', () => {
    const { engine, renderer, page } = mountedEngine();
    expect(page.doc.documentElement.dataset.previewEngines).toBe('1');
    engine.dispose();
    expect(page.doc.documentElement.dataset.previewEngines).toBe('0');
    expect(renderer.loop).toBeNull();
    expect(engine.isDisposed).toBe(true);
  });
});

describe('自查補的情況', () => {
  it('motions/ 底下每個動作檔的錯誤版，rule_id 都對得到該動作自己的後端規則', () => {
    const dir = new URL('motions/', REPO);
    const files = readdirSync(dir).filter((f) => f.endsWith('.json') && f !== 'motion.schema.json');
    expect(files.length).toBeGreaterThan(0);
    for (const file of files) {
      const motion = parseMotion(readFileSync(new URL(file, dir), 'utf8'));
      if (motion.errors.length === 0) continue;
      const rulesFile = new URL(`src/groundedcoach/exercises/${motion.id}/rules.json`, REPO);
      expect(existsSync(rulesFile), `${file} 有錯誤版，但後端沒有 ${motion.id} 的規則檔`).toBe(true);
      const rules: { form_checks: { id: string }[] } = JSON.parse(readFileSync(rulesFile, 'utf8'));
      expect(() => checkErrorRules(motion, rules.form_checks.map((r) => r.id)), file).not.toThrow();
    }
  });

  it('掛上後才給動作：迴圈開始跑；換成 null（不轉台）就停', () => {
    const { engine, renderer } = mountedEngine(null);
    expect(engine.isLooping).toBe(false);
    engine.setMotion(curl());
    expect(engine.isLooping).toBe(true);
    expect(renderer.loop).not.toBeNull();
    engine.setMotion(null);
    expect(engine.isLooping).toBe(false);
  });

  it('不合法的節奏丟錯，但引擎維持原本的節奏，之後還能換動作', () => {
    const { engine, renderer } = mountedEngine();
    expect(() => engine.setTempo(0)).toThrow(RangeError);
    expect(() => engine.setMotion(curl())).not.toThrow();
    for (let i = 0; i <= 90; i++) renderer.loop?.(i * (1000 / 60));
    expect(engine.phase).toBeCloseTo(0.5, 6);
  });

  it('建 WebGL 失敗（mount 丟錯）時不算進 data-preview-engines，dispose 也不會減', () => {
    const page = fakePage();
    page.doc.documentElement.dataset.previewEngines = '1'; // 頁面上已經有另一個在跑
    const engine = new PreviewEngine({
      createRenderer: () => {
        throw new Error('沒有 WebGL');
      },
    });
    expect(() => engine.mount(page.canvas)).toThrow(/WebGL/);
    engine.dispose();
    expect(page.doc.documentElement.dataset.previewEngines).toBe('1');
  });

  it('迴圈停著（離開視窗）時「最近 1 秒 fps」是 0，不會停在上一個數字', () => {
    const { engine, renderer, page } = mountedEngine();
    for (let i = 0; i <= 60; i++) renderer.loop?.(i * (1000 / 60));
    expect(engine.getStats().fps).toBeGreaterThan(50);
    page.setInView(false);
    expect(engine.getStats().fps).toBe(0);
  });
});

describe('沒有 GPU（軟體渲染）時降幀', () => {
  /** 回報指定顯示卡字串的假 renderer（WebGLRenderer.getContext() 的最小替身）。 */
  class GpuRenderer extends FakeRenderer {
    readonly gpu: string
    constructor(gpu: string) {
      super()
      this.gpu = gpu
    }
    getContext() {
      const ext = { UNMASKED_RENDERER_WEBGL: 0x9246 }
      return {
        getExtension: (name: string) => (name === 'WEBGL_debug_renderer_info' ? ext : null),
        getParameter: (p: number) => (p === 0x9246 ? this.gpu : ''),
      }
    }
  }
  function rendersPerSecond(gpu: string) {
    const page = fakePage()
    const renderer = new GpuRenderer(gpu)
    const engine = new PreviewEngine({ spinSpeed: 0, createRenderer: () => renderer })
    engine.setMotion(curl())
    engine.mount(page.canvas)
    const before = renderer.renders
    for (let i = 0; i <= 60; i++) renderer.loop?.(5000 + (i * 1000) / 60)
    return { renders: renderer.renders - before, phase: engine.phase }
  }

  it('SwiftShader：每秒最多約 12 張；有 GPU：照每幀畫；動作進度一樣（照時間播）', () => {
    const soft = rendersPerSecond('ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero)), SwiftShader driver)')
    const gpu = rendersPerSecond('ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)')
    expect(soft.renders).toBeLessThanOrEqual(13)
    expect(soft.renders).toBeGreaterThanOrEqual(10)
    expect(gpu.renders).toBeGreaterThanOrEqual(55)
    expect(Math.abs(soft.phase - gpu.phase)).toBeLessThan(0.05)
  })
})
