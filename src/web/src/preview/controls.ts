/**
 * 播放用的小零件：照時間推進的動作時鐘、更新率統計、看不到就停的偵測、水平拖曳轉視角。
 * 都不碰 WebGL，測試可以直接用（playback.test.ts）。
 */

/**
 * 兩次畫面更新之間最多算幾秒。分頁切回來、卡一下之後不會一次跳一大段；
 * 代價是每秒不到 10 次更新時動作會變慢（量測表的循環秒數會照實反映）。
 */
export const MAX_FRAME_DT = 0.1;

/** 動作時鐘：照經過的秒數推進進度（0–1 循環），不照畫格數，所以每秒 30 次或 60 次更新一樣快。 */
export class PlaybackClock {
  /** 目前進度，0 <= phase < 1。 */
  phase = 0;
  playing = true;
  private secPerRep: number;

  constructor(secPerRep: number) {
    this.secPerRep = checkSeconds(secPerRep);
  }

  get loopSec(): number {
    return this.secPerRep;
  }

  setLoopSec(secPerRep: number): void {
    this.secPerRep = checkSeconds(secPerRep);
  }

  seek(phase: number): void {
    if (!Number.isFinite(phase)) throw new RangeError(`phase 要是有限的數字，拿到 ${phase}`);
    this.phase = phase - Math.floor(phase);
  }

  /** 推進 dt 秒（暫停時不動）；回傳這一步有沒有跨過循環終點。 */
  advance(dtSec: number): boolean {
    if (!this.playing || dtSec <= 0) return false;
    const next = this.phase + dtSec / this.secPerRep;
    this.phase = next - Math.floor(next);
    return next >= 1;
  }
}

function checkSeconds(sec: number): number {
  if (!(Number.isFinite(sec) && sec > 0)) throw new RangeError(`每下秒數要是正數，拿到 ${sec}`);
  return sec;
}

/** `?fps=1` 顯示、量測腳本讀的數字。 */
export interface PreviewStats {
  /** 最近 1 秒畫了幾張。 */
  fps: number;
  /** 從開始統計到現在的平均每秒張數。 */
  avgFps: number;
  /** 開始統計後過了幾秒。 */
  elapsedSec: number;
  /** 跑完幾個循環。 */
  loops: number;
  /** 實際一個循環幾秒（第一次跨過終點到最後一次之間的平均）；還不到兩次就是 null。 */
  loopSec: number | null;
}

/** 更新率與循環秒數統計，時間一律用畫面更新回呼給的時間戳（毫秒）。 */
export class FrameStats {
  private first: number | null = null;
  private last: number | null = null;
  private frames = 0;
  private recent: number[] = [];
  private firstWrap: number | null = null;
  private lastWrap: number | null = null;
  private wraps = 0;

  reset(): void {
    this.first = this.last = this.firstWrap = this.lastWrap = null;
    this.frames = this.wraps = 0;
    this.recent = [];
  }

  /** 記一張；`wrapped` = 這一張跨過了循環終點。 */
  frame(nowMs: number, wrapped: boolean): void {
    this.first ??= nowMs;
    this.last = nowMs;
    this.frames += 1;
    this.recent.push(nowMs);
    while (this.recent.length > 0 && this.recent[0] <= nowMs - 1000) this.recent.shift();
    if (wrapped) {
      this.firstWrap ??= nowMs;
      this.lastWrap = nowMs;
      this.wraps += 1;
    }
  }

  snapshot(): PreviewStats {
    const elapsedMs = this.first === null || this.last === null ? 0 : this.last - this.first;
    return {
      fps: this.recent.length,
      avgFps: elapsedMs > 0 ? ((this.frames - 1) * 1000) / elapsedMs : 0,
      elapsedSec: elapsedMs / 1000,
      loops: this.wraps,
      loopSec:
        this.wraps >= 2 && this.firstWrap !== null && this.lastWrap !== null
          ? (this.lastWrap - this.firstWrap) / 1000 / (this.wraps - 1)
          : null,
    };
  }
}

/**
 * 盯著畫布看不看得到：離開視窗（IntersectionObserver）或分頁被藏起來（visibilitychange）都算看不到。
 * 狀態變了才呼叫 `onChange`；回傳取消函式。瀏覽器沒有 IntersectionObserver 時只看分頁。
 */
export function watchVisibility(canvas: HTMLCanvasElement, onChange: (visible: boolean) => void): () => void {
  const doc = canvas.ownerDocument;
  let inView = true;
  let visible = doc.visibilityState !== 'hidden';
  let reported = visible;
  const report = () => {
    const now = inView && doc.visibilityState !== 'hidden';
    if (now === reported) return;
    reported = now;
    onChange(now);
  };
  const onVisibility = () => {
    visible = doc.visibilityState !== 'hidden';
    report();
  };
  doc.addEventListener('visibilitychange', onVisibility);

  const IO = doc.defaultView?.IntersectionObserver;
  const observer = IO
    ? new IO((entries) => {
        const entry = entries[entries.length - 1];
        if (!entry) return;
        inView = entry.isIntersecting;
        report();
      })
    : null;
  observer?.observe(canvas);
  if (!visible) onChange(false);

  return () => {
    doc.removeEventListener('visibilitychange', onVisibility);
    observer?.disconnect();
  };
}

/** 拖多遠（px）才算拖曳；比這短的是點一下。 */
export const DRAG_THRESHOLD_PX = 6;
/** 水平拖 1 px 轉幾弧度：拖過 240 px 的小框約轉 140 度。 */
export const RADIANS_PER_PX = 0.01;

export interface DragRotate {
  /** 上一次按下到放開之間有沒有拖過（拖過就不算點一下，給「點一下放大」判斷）。 */
  wasDrag(): boolean;
  detach(): void;
}

/**
 * 水平拖曳轉視角。不用 OrbitControls（它會吃掉所有觸控，頁面就捲不動）：
 * 畫布設 `touch-action: pan-y`，直向滑動交給瀏覽器捲頁，橫向的才轉人偶。
 */
export function attachDragRotate(canvas: HTMLCanvasElement, onRotate: (radians: number) => void): DragRotate {
  canvas.style.touchAction = 'pan-y';
  let pointer: number | null = null;
  let startX = 0;
  let lastX = 0;
  let dragged = false;

  const down = (e: PointerEvent) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    pointer = e.pointerId;
    startX = lastX = e.clientX;
    dragged = false;
    canvas.setPointerCapture?.(e.pointerId);
  };
  const move = (e: PointerEvent) => {
    if (e.pointerId !== pointer) return;
    if (!dragged && Math.abs(e.clientX - startX) < DRAG_THRESHOLD_PX) return;
    if (!dragged) lastX = startX;
    dragged = true;
    onRotate((e.clientX - lastX) * RADIANS_PER_PX);
    lastX = e.clientX;
  };
  const up = (e: PointerEvent) => {
    if (e.pointerId === pointer) pointer = null;
  };

  canvas.addEventListener('pointerdown', down);
  canvas.addEventListener('pointermove', move);
  canvas.addEventListener('pointerup', up);
  canvas.addEventListener('pointercancel', up);
  return {
    wasDrag: () => dragged,
    detach() {
      canvas.removeEventListener('pointerdown', down);
      canvas.removeEventListener('pointermove', move);
      canvas.removeEventListener('pointerup', up);
      canvas.removeEventListener('pointercancel', up);
    },
  };
}
