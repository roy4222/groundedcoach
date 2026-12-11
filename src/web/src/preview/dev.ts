/**
 * preview-dev.html 的進入點：只給開發和截圖用，不進正式頁面。
 * 網址參數：`?spin=0` 不轉、`?yaw=30` 起始朝向（度）。
 */
import { MathUtils } from 'three';
import { PreviewEngine } from './engine';

function numberParam(params: URLSearchParams, key: string): number | undefined {
  const raw = params.get(key);
  if (raw === null || raw.trim() === '') return undefined;
  const value = Number(raw);
  return Number.isFinite(value) ? value : undefined;
}

const canvas = document.querySelector<HTMLCanvasElement>('#preview');
if (!canvas) throw new Error('preview-dev.html 少了 <canvas id="preview">');

const params = new URLSearchParams(window.location.search);
const yawDegrees = numberParam(params, 'yaw');
const engine = new PreviewEngine({
  spinSpeed: numberParam(params, 'spin'),
  yaw: yawDegrees === undefined ? undefined : MathUtils.degToRad(yawDegrees),
});
engine.mount(canvas);

const observer = new ResizeObserver(() => engine.resize());
observer.observe(canvas);

// 等兩個畫面更新，確定第一張已經畫上去，自動截圖看這個旗標。
requestAnimationFrame(() =>
  requestAnimationFrame(() => {
    document.documentElement.dataset.previewReady = 'true';
  }),
);

import.meta.hot?.dispose(() => {
  observer.disconnect();
  engine.dispose();
});
