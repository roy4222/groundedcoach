import {
  AmbientLight,
  type BufferGeometry,
  CircleGeometry,
  Color,
  DirectionalLight,
  type Material,
  MathUtils,
  Mesh,
  MeshBasicMaterial,
  OrthographicCamera,
  Scene,
  type Texture,
  Timer,
  Vector3,
  WebGLRenderer,
} from 'three';
import { createRig, type Rig } from './rig';

export interface PreviewEngineOptions {
  /** 轉台速度（弧度／秒）；0 = 不轉。 */
  spinSpeed?: number;
  /** 人偶起始朝向（弧度，繞 y 軸）；0 = 正面朝鏡頭。 */
  yaw?: number;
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

/**
 * 3D 預覽：一個場景、一個正交鏡頭、一個人偶，畫在給定的 canvas 上。
 * 用法：`const e = new PreviewEngine(); e.mount(canvas);` 畫布大小變了呼叫 `resize()`，不用了呼叫 `dispose()`。
 */
export class PreviewEngine {
  readonly rig: Rig;
  private readonly scene = new Scene();
  private readonly camera = new OrthographicCamera();
  private readonly timer = new Timer();
  private readonly spinSpeed: number;
  private renderer: WebGLRenderer | null = null;
  private disposed = false;

  constructor(options: PreviewEngineOptions = {}) {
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

  mount(canvas: HTMLCanvasElement): void {
    if (this.disposed) throw new Error('PreviewEngine 已經 dispose，不能再 mount');
    if (this.renderer) throw new Error('PreviewEngine 已經 mount 過了');
    this.renderer = new WebGLRenderer({ canvas, antialias: true });
    this.timer.connect(canvas.ownerDocument);
    // Timer 從建構時開始計時；不歸零的話，晚一點才 mount 會讓第一幀轉一大下。
    this.timer.reset();
    this.resize();
    this.renderer.setAnimationLoop((timestamp) => this.frame(timestamp));
  }

  /** 照 canvas 目前的 CSS 大小調整繪圖緩衝與鏡頭範圍。 */
  resize(): void {
    const renderer = this.renderer;
    if (!renderer) return;
    const canvas = renderer.domElement;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (width === 0 || height === 0) return;

    renderer.setPixelRatio(Math.min(window.devicePixelRatio, MAX_PIXEL_RATIO));
    renderer.setSize(width, height, false);

    const aspect = width / height;
    const halfHeight = Math.max(VIEW_HEIGHT, MIN_VIEW_WIDTH / aspect) / 2;
    const halfWidth = halfHeight * aspect;
    this.camera.left = -halfWidth;
    this.camera.right = halfWidth;
    this.camera.top = halfHeight;
    this.camera.bottom = -halfHeight;
    this.camera.updateProjectionMatrix();
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.renderer?.setAnimationLoop(null);
    this.timer.dispose();

    const geometries = new Set<BufferGeometry>();
    const materials = new Set<Material>();
    this.scene.traverse((obj) => {
      if (!(obj instanceof Mesh)) return;
      geometries.add(obj.geometry);
      for (const m of [obj.material].flat() as Material[]) materials.add(m);
    });
    for (const g of geometries) g.dispose();
    for (const m of materials) {
      for (const value of Object.values(m)) {
        if ((value as Texture | null)?.isTexture) (value as Texture).dispose();
      }
      m.dispose();
    }

    this.renderer?.dispose();
    this.renderer = null;
  }

  private frame(timestamp: number): void {
    const renderer = this.renderer;
    if (!renderer) return;
    this.timer.update(timestamp);
    this.rig.root.rotation.y += this.spinSpeed * this.timer.getDelta();
    renderer.render(this.scene, this.camera);
  }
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
