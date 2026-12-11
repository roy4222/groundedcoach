/**
 * preview-dev.html 的進入點：只給開發和截圖用，不進正式頁面。
 * 網址參數：`?spin=0` 不轉、`?yaw=30` 起始朝向（度）。
 * 擺姿勢（ROY-622）：`?move=bicep_curl` 讀 motions/bicep_curl.json、`?phase=0.5` 動作進度（預設 0）、
 * `?pose=left_elbow:-140,0,0;right_elbow:-140,0,0` 手調關節角度（度，蓋過動作檔）。
 */
import { MathUtils } from 'three';
import { PreviewEngine } from './engine';
import type { JointName } from './joints';
import { parseMotion } from './motion-format';
import { applyPose, parsePoseParam } from './pose';
import { type JointRotations, sample, toQuaternion } from './sampler';

/** motions/ 底下每個 JSON 的原文（要原文才量得到位元組數），用 `?move=` 的 id 挑。 */
const MOTION_FILES = import.meta.glob<string>('@motions/*.json', { eager: true, query: '?raw', import: 'default' });

function numberParam(params: URLSearchParams, key: string): number | undefined {
  const raw = params.get(key);
  if (raw === null || raw.trim() === '') return undefined;
  const value = Number(raw);
  return Number.isFinite(value) ? value : undefined;
}

/** `?move=`、`?phase=`、`?pose=` 要的姿勢；都沒給就是站姿。 */
function poseFromParams(params: URLSearchParams): Partial<JointRotations> {
  const rotations: Partial<JointRotations> = {};
  const move = params.get('move');
  if (move) {
    const file = Object.entries(MOTION_FILES).find(([path]) => path.endsWith(`/${move}.json`));
    if (!file) throw new Error(`?move=${move}：motions/ 底下沒有 ${move}.json`);
    Object.assign(rotations, sample(parseMotion(file[1]), numberParam(params, 'phase') ?? 0));
  }
  const pose = params.get('pose');
  if (pose) {
    for (const [name, angles] of Object.entries(parsePoseParam(pose))) {
      if (angles) rotations[name as JointName] = toQuaternion(angles);
    }
  }
  return rotations;
}

const canvas = document.querySelector<HTMLCanvasElement>('#preview');
if (!canvas) throw new Error('preview-dev.html 少了 <canvas id="preview">');

const params = new URLSearchParams(window.location.search);
const yawDegrees = numberParam(params, 'yaw');
const engine = new PreviewEngine({
  spinSpeed: numberParam(params, 'spin'),
  yaw: yawDegrees === undefined ? undefined : MathUtils.degToRad(yawDegrees),
});
applyPose(engine.rig, poseFromParams(params));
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
