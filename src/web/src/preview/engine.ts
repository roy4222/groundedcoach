import {
  AmbientLight,
  type BufferGeometry,
  type Camera,
  CircleGeometry,
  Color,
  DirectionalLight,
  type Material,
  MathUtils,
  Mesh,
  MeshBasicMaterial,
  type Object3D,
  OrthographicCamera,
  Scene,
  type Texture,
  Vector3,
  WebGLRenderer,
} from 'three';
import {
  attachDragRotate,
  type DragRotate,
  FrameStats,
  MAX_FRAME_DT,
  PlaybackClock,
  type PreviewStats,
  watchVisibility,
} from './controls';
import { pickError } from './errors';
import type { Motion, MotionError } from './motion-format';
import { plantFeet } from './planting';
import { applyPose } from './pose';
import { createRig, placeGoblet, type Rig, setHighlight, setProp } from './rig';
import { type JointRotations, sample, sampleError } from './sampler';

/** demo＝正確的示範；error＝常見錯誤版（姿勢照覆寫表、出錯的部位標紅）。 */
export type PreviewMode = 'demo' | 'error';

/** 引擎用到的 WebGLRenderer 功能；測試換成假的，不用真的 WebGL。 */
export interface RendererLike {
  setAnimationLoop(callback: ((timestamp: number) => void) | null): void;
  render(scene: Object3D, camera: Camera): void;
  setPixelRatio(ratio: number): void;
  setSize(width: number, height: number, updateStyle?: boolean): void;
  dispose(): void;
}

export interface PreviewEngineOptions {
  /** 轉台速度（弧度／秒）；0 = 不轉。 */
  spinSpeed?: number;
  /** 人偶起始朝向（弧度，繞 y 軸）；0 = 正面朝鏡頭。 */
  yaw?: number;
  /** 畫素比上限（手機太燙、太慢時調低）；不是正數就用預設 2。 */
  maxPixelRatio?: number;
  /** 測試用：換掉 WebGLRenderer。 */
  createRenderer?: (canvas: HTMLCanvasElement) => RendererLike;
}

/**
 * 沒有 GPU（瀏覽器用軟體渲染：SwiftShader、llvmpipe）時每秒最多畫幾張。
 * 軟體渲染整個 CPU 在畫小人，會拖慢同一頁的影片、骨架和測試；動作照時間播，降幀只是比較不順。
 */
const SOFTWARE_MAX_FPS = 12;
const SOFTWARE_RENDERER = /swiftshader|llvmpipe|softpipe|software/i;

/** 讀 WebGL 的顯示卡字串，判斷是不是軟體渲染；讀不到就當有 GPU。 */
function isSoftwareRenderer(renderer: RendererLike): boolean {
  const gl = (renderer as { getContext?: () => WebGLRenderingContext | null }).getContext?.();
  if (!gl) return false;
  const info = gl.getExtension('WEBGL_debug_renderer_info') as { UNMASKED_RENDERER_WEBGL: number } | null;
  const name = info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : '';
  return typeof name === 'string' && SOFTWARE_RENDERER.test(name);
}

/** 跟 preview-dev.html 的頁面底色一致，第一張畫好前不會閃。 */
const BACKGROUND_COLOR = 0xf1f0ec;
const MAX_PIXEL_RATIO = 2;
const DEFAULT_SPIN_SPEED = 0.35;
const DEFAULT_YAW = -0.6;
/** 鏡頭仰角：從斜上方約 30 度往下看。 */
const CAMERA_ELEVATION = MathUtils.degToRad(30);
const LOOK_AT = new Vector3(0, 1.0, 0);
/** 畫面至少要看得到的世界範圍（高、寬），人偶連啞鈴約 2.2 高、1 寬。 */
const VIEW_HEIGHT = 2.75;
const MIN_VIEW_WIDTH = 1.6;
/** 沒有動作（站著不動）時拿的東西：跟人偶剛建好一樣，兩手各一個啞鈴。 */
const DEFAULT_PROP: Motion['prop'] = { kind: 'dumbbell', hands: 'both', grip: 'supinated' };
/** 頁面上同時活著幾個引擎（每個一個 WebGL context），寫在 <html data-preview-engines>，給 e2e 看。 */
const ENGINE_COUNT_ATTR = 'previewEngines';

/**
 * 3D 預覽：一個場景、一個正交鏡頭、一個人偶，畫在給定的 canvas 上。
 * 用法：`const e = new PreviewEngine(); e.setMotion(motion); e.mount(canvas);` 不用了呼叫 `dispose()`。
 * 畫布大小變了會自己調；畫布離開視窗或分頁被藏起來就停止更新，看得到再接著跑。
 */
export class PreviewEngine {
  readonly rig: Rig;
  private readonly scene = new Scene();
  private readonly camera = new OrthographicCamera();
  private readonly options: PreviewEngineOptions;
  private readonly spinSpeed: number;
  private readonly clock = new PlaybackClock(1);
  private readonly stats = new FrameStats();
  private motion: Motion | null = null;
  private error: MotionError | null = null;
  private tempo: number | null = null;
  private poseOverride: Partial<JointRotations> = {};
  private canvas: HTMLCanvasElement | null = null;
  private renderer: RendererLike | null = null;
  /** 兩張之間至少隔幾毫秒；0＝每幀都畫（有 GPU）。 */
  private minFrameMs = 0;
  /** 有沒有算進 <html data-preview-engines>（建 WebGL 失敗時沒算，dispose 也不能減）。 */
  private counted = false;
  private cleanups: (() => void)[] = [];
  private drag: DragRotate | null = null;
  private visible = true;
  private looping = false;
  private lastTimestamp: number | null = null;
  private renderQueued = false;
  private disposed = false;

  constructor(options: PreviewEngineOptions = {}) {
    this.options = options;
    this.spinSpeed = options.spinSpeed ?? DEFAULT_SPIN_SPEED;
    this.scene.background = new Color(BACKGROUND_COLOR);

    // 卡通材質只把「直射光」切成色塊；環境光補底，讓暗面不會死黑。
    this.scene.add(new AmbientLight(0xffffff, 1.0));
    const sun = new DirectionalLight(0xffffff, 2.3);
    sun.position.set(-2, 4, 3);
    this.scene.add(sun);

    this.scene.add(createGroundShadow());

    this.rig = createRig();
    this.rig.root.rotation.y = options.yaw ?? DEFAULT_YAW;
    this.scene.add(this.rig.root);

    const distance = 10;
    this.camera.position
      .set(0, Math.sin(CAMERA_ELEVATION), Math.cos(CAMERA_ELEVATION))
      .multiplyScalar(distance)
      .add(LOOK_AT);
    this.camera.lookAt(LOOK_AT);
    this.camera.near = 0.1;
    this.camera.far = distance * 3;
  }

  // ── 播放 ────────────────────────────────────────────

  /** 換動作（null＝站著不動）。回到示範版、進度 0。 */
  setMotion(motion: Motion | null): void {
    this.motion = motion;
    this.error = null;
    setHighlight(this.rig, []);
    setProp(this.rig, motion ? motion.prop : DEFAULT_PROP);
    this.clock.seek(0);
    this.syncLoopSec();
    this.stats.reset();
    this.syncLoop();
    this.refresh();
  }

  /**
   * 切示範或常見錯誤版。錯誤版用 `errorId` 挑（動作檔 errors[].id，也接受 rule_id）；不給就第一個。
   * 動作檔沒有這個錯誤版就丟錯。
   */
  setMode(mode: PreviewMode, errorId?: string): void {
    if (mode === 'demo') {
      this.error = null;
      setHighlight(this.rig, []);
    } else {
      const motion = this.motion;
      if (!motion) throw new Error('還沒有動作（先 setMotion），不能切錯誤版');
      const error = pickError(motion, errorId);
      if (!error) throw new Error(`${motion.id} 沒有錯誤版 ${errorId ?? '（errors 是空的）'}`);
      this.error = error;
      setHighlight(this.rig, error.highlight);
    }
    this.stats.reset();
    this.refresh();
  }

  /** 每下幾秒；null＝照動作檔的 loop_sec。（讓 3D 跟著本人節奏用，還沒排票。） */
  setTempo(secPerRep: number | null): void {
    // 先驗再存：不合法的值丟 RangeError，引擎維持原本的節奏。
    if (secPerRep !== null) this.clock.setLoopSec(secPerRep);
    this.tempo = secPerRep;
    this.syncLoopSec();
    this.stats.reset();
  }

  play(): void {
    this.clock.playing = true;
    this.stats.reset();
    this.syncLoop();
  }

  pause(): void {
    this.clock.playing = false;
    this.syncLoop();
  }

  get playing(): boolean {
    return this.clock.playing;
  }

  /** 跳到某個進度（0–1，會繞回）。 */
  seek(phase: number): void {
    this.clock.seek(phase);
    this.refresh();
  }

  get phase(): number {
    return this.clock.phase;
  }

  /** 目前的動作（setMotion 給的）。 */
  get currentMotion(): Motion | null {
    return this.motion;
  }

  /** 目前的錯誤版；示範模式是 null。 */
  get activeError(): MotionError | null {
    return this.error;
  }

  get mode(): PreviewMode {
    return this.error ? 'error' : 'demo';
  }

  /** 蓋在動作上的關節旋轉（dev 頁手調姿勢用）；給空物件就取消。 */
  setPoseOverride(rotations: Partial<JointRotations>): void {
    this.poseOverride = rotations;
    this.refresh();
  }

  /** 繞 y 軸轉人偶（弧度），水平拖曳用。 */
  rotateBy(radians: number): void {
    this.rig.root.rotation.y += radians;
    this.refresh();
  }

  get yaw(): number {
    return this.rig.root.rotation.y;
  }

  /** 更新率與循環秒數（切動作、切模式、改節奏、重新開始播放時歸零）。迴圈停著時「最近 1 秒」是 0。 */
  getStats(): PreviewStats {
    const stats = this.stats.snapshot();
    return this.looping ? stats : { ...stats, fps: 0 };
  }

  /** 統計歸零，從現在重新算（量測時按「重新計時」）。 */
  resetStats(): void {
    this.stats.reset();
  }

  /** 剛剛那次按下到放開有沒有拖過；拖過就不該當成「點一下」。 */
  wasDrag(): boolean {
    return this.drag?.wasDrag() ?? false;
  }

  // ── 畫面 ────────────────────────────────────────────

  mount(canvas: HTMLCanvasElement): void {
    if (this.disposed) throw new Error('PreviewEngine 已經 dispose，不能再 mount');
    if (this.renderer) throw new Error('PreviewEngine 已經 mount 過了');
    this.renderer = this.options.createRenderer?.(canvas) ?? new WebGLRenderer({ canvas, antialias: true });
    this.minFrameMs = isSoftwareRenderer(this.renderer) ? 1000 / SOFTWARE_MAX_FPS : 0;
    this.canvas = canvas;
    changeEngineCount(canvas.ownerDocument, +1);
    this.counted = true;

    this.drag = attachDragRotate(canvas, (radians) => this.rotateBy(radians));
    this.cleanups.push(() => this.drag?.detach());
    this.cleanups.push(
      watchVisibility(canvas, (visible) => {
        this.visible = visible;
        this.syncLoop();
      }),
    );
    const RO = canvas.ownerDocument.defaultView?.ResizeObserver;
    if (RO) {
      const observer = new RO(() => this.resize());
      observer.observe(canvas);
      this.cleanups.push(() => observer.disconnect());
    }

    this.resize();
    this.syncLoop();
  }

  /** 照 canvas 目前的 CSS 大小調整繪圖緩衝與鏡頭範圍（掛了 ResizeObserver，通常不用自己叫）。 */
  resize(): void {
    const renderer = this.renderer;
    const canvas = this.canvas;
    if (!renderer || !canvas) return;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (width === 0 || height === 0) return;

    const dpr = canvas.ownerDocument.defaultView?.devicePixelRatio ?? 1;
    const cap = this.options.maxPixelRatio;
    renderer.setPixelRatio(Math.min(dpr, cap !== undefined && cap > 0 ? cap : MAX_PIXEL_RATIO));
    renderer.setSize(width, height, false);

    const aspect = width / height;
    const halfHeight = Math.max(VIEW_HEIGHT, MIN_VIEW_WIDTH / aspect) / 2;
    const halfWidth = halfHeight * aspect;
    this.camera.left = -halfWidth;
    this.camera.right = halfWidth;
    this.camera.top = halfHeight;
    this.camera.bottom = -halfHeight;
    this.camera.updateProjectionMatrix();
    this.refresh();
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.renderer?.setAnimationLoop(null);
    this.looping = false;
    for (const cleanup of this.cleanups.splice(0)) cleanup();
    if (this.canvas && this.counted) changeEngineCount(this.canvas.ownerDocument, -1);
    this.counted = false;

    const geometries = new Set<BufferGeometry>();
    const materials = new Set<Material>(Object.values(this.rig.materials));
    this.scene.traverse((obj) => {
      if (!(obj instanceof Mesh)) return;
      geometries.add(obj.geometry);
      for (const m of [obj.material].flat() as Material[]) materials.add(m);
    });
    for (const g of geometries) g.dispose();
    const textures = new Set<Texture>();
    for (const m of materials) {
      for (const value of Object.values(m)) {
        if ((value as Texture | null)?.isTexture) textures.add(value as Texture);
      }
      m.dispose();
    }
    for (const t of textures) t.dispose();

    this.renderer?.dispose();
    this.renderer = null;
    this.canvas = null;
  }

  get isDisposed(): boolean {
    return this.disposed;
  }

  /** 畫面更新迴圈有沒有在跑（看不到、暫停又不轉台時是 false）。 */
  get isLooping(): boolean {
    return this.looping;
  }

  // ── 內部 ────────────────────────────────────────────

  private syncLoopSec(): void {
    const sec = this.tempo ?? this.motion?.loop_sec;
    if (sec !== undefined) this.clock.setLoopSec(sec);
  }

  /** 需要一直更新：看得到，而且（有動作在播或在轉台）。 */
  private syncLoop(): void {
    const renderer = this.renderer;
    if (!renderer || this.disposed) return;
    const want = this.visible && ((this.motion !== null && this.clock.playing) || this.spinSpeed !== 0);
    if (want === this.looping) {
      if (!want) this.refresh();
      return;
    }
    this.looping = want;
    // 停過再開：下一張的經過時間從 0 算，不會一次跳一大段；統計也重來。
    this.lastTimestamp = null;
    if (want) this.stats.reset();
    renderer.setAnimationLoop(want ? this.onFrame : null);
    if (!want) this.refresh();
  }

  private readonly onFrame = (timestamp: number): void => {
    // 軟體渲染：離上一張不到 minFrameMs 就跳過；經過時間留到下一張一起算，動作照時間播。
    if (this.minFrameMs > 0 && this.lastTimestamp !== null && timestamp - this.lastTimestamp < this.minFrameMs - 0.5) return;
    const dt =
      this.lastTimestamp === null ? 0 : Math.min(Math.max((timestamp - this.lastTimestamp) / 1000, 0), MAX_FRAME_DT);
    this.lastTimestamp = timestamp;
    const wrapped = this.motion !== null && this.clock.advance(dt);
    this.rig.root.rotation.y += this.spinSpeed * dt;
    this.stats.frame(timestamp, wrapped);
    this.draw();
  };

  /** 迴圈沒在跑時（暫停、拖曳、換模式），補畫一張；看不到就不畫。 */
  private refresh(): void {
    if (!this.renderer || this.looping || !this.visible || this.disposed) return;
    const raf = this.canvas?.ownerDocument.defaultView?.requestAnimationFrame;
    if (!raf) {
      this.draw();
      return;
    }
    if (this.renderQueued) return;
    this.renderQueued = true;
    raf(() => {
      this.renderQueued = false;
      if (!this.looping && !this.disposed) this.draw();
    });
  }

  private draw(): void {
    const renderer = this.renderer;
    if (!renderer) return;
    this.applyCurrentPose();
    renderer.render(this.scene, this.camera);
  }

  private applyCurrentPose(): void {
    const motion = this.motion;
    const phase = this.clock.phase;
    const rotations: Partial<JointRotations> = motion
      ? this.error
        ? sampleError(motion, this.error, phase)
        : sample(motion, phase)
      : {};
    applyPose(this.rig, { ...rotations, ...this.poseOverride });
    // 骨盆固定時蹲下、屈膝會讓腳離地：把較低的腳踝放回站姿高度（站姿從休息姿勢量，planting.ts）。
    plantFeet(this.rig);
    placeGoblet(this.rig);
  }
}

function changeEngineCount(doc: Document, delta: number): void {
  const data = doc.documentElement?.dataset;
  if (!data) return;
  data[ENGINE_COUNT_ATTR] = String(Math.max(0, Number(data[ENGINE_COUNT_ATTR] ?? 0) + delta));
}

/** 腳下一塊淡淡的圓形影子，讓人偶看起來站在地上。 */
function createGroundShadow(): Mesh {
  const shadow = new Mesh(
    new CircleGeometry(0.5, 40),
    new MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.1, depthWrite: false }),
  );
  shadow.rotation.x = -Math.PI / 2;
  shadow.position.y = 0.001;
  return shadow;
}
