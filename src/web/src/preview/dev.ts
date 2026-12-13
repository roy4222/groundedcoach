/**
 * preview-dev.html 的進入點：只給開發和截圖用，不進正式頁面。
 * 網址參數：`?spin=0` 不轉、`?yaw=30` 起始朝向（度）、`?dpr=1` 畫素比上限。
 * 動作（ROY-622、ROY-653）：`?move=bicep_curl` 讀 motions/bicep_curl.json 並循環播放；
 * `?mode=error` 播常見錯誤版（`&error=<id>` 挑哪一個，預設第一個）；`?tempo=2` 每下秒數；
 * `?phase=0.5` 停在某個進度（擺姿勢用）；`?play=0` 停在進度 0；
 * `?pose=left_elbow:-140,0,0;right_elbow:-140,0,0` 手調關節角度（度，蓋過動作檔，並停住）。
 * 畫面可以水平拖曳轉視角。
 */
import { MathUtils } from 'three';
import { PreviewEngine } from './engine';
import type { JointName } from './joints';
import { parseMotion } from './motion-format';
import { parsePoseParam } from './pose';
import { type JointRotations, toQuaternion } from './sampler';

/** motions/ 底下每個 JSON 的原文（要原文才量得到位元組數），用 `?move=` 的 id 挑。 */
const MOTION_FILES = import.meta.glob<string>('@motions/*.json', { eager: true, query: '?raw', import: 'default' });

function numberParam(params: URLSearchParams, key: string): number | undefined {
  const raw = params.get(key);
  if (raw === null || raw.trim() === '') return undefined;
  const value = Number(raw);
  return Number.isFinite(value) ? value : undefined;
}

/** `?pose=` 的關節旋轉；沒給就是空的。 */
function poseOverrideFromParams(params: URLSearchParams): Partial<JointRotations> {
  const rotations: Partial<JointRotations> = {};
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
  maxPixelRatio: numberParam(params, 'dpr'),
});

const move = params.get('move');
if (move) {
  const file = Object.entries(MOTION_FILES).find(([path]) => path.endsWith(`/${move}.json`));
  if (!file) throw new Error(`?move=${move}：motions/ 底下沒有 ${move}.json`);
  engine.setMotion(parseMotion(file[1]));
  if (params.get('mode') === 'error') engine.setMode('error', params.get('error') ?? undefined);
  const tempo = numberParam(params, 'tempo');
  if (tempo !== undefined && tempo > 0) engine.setTempo(tempo);
}
const phase = numberParam(params, 'phase');
if (phase !== undefined) engine.seek(phase);
const override = poseOverrideFromParams(params);
engine.setPoseOverride(override);
if (phase !== undefined || params.get('play') === '0' || Object.keys(override).length > 0) engine.pause();
engine.mount(canvas);

// 等兩個畫面更新，確定第一張已經畫上去，自動截圖看這個旗標。
requestAnimationFrame(() =>
  requestAnimationFrame(() => {
    document.documentElement.dataset.previewReady = 'true';
  }),
);

import.meta.hot?.dispose(() => engine.dispose());
