import { Vector3 } from 'three';
import { createRig, type Rig } from './rig';

/**
 * 腳踩地（ROY-641）。人偶的骨盆掛在固定高度，蹲下、屈膝時腳會離地、往前滑。
 * 每次擺完姿勢就把整個身體（骨盆）移一下：較低那隻腳踝回到站姿的高度，兩腳踝的中點回到站姿的前後左右位置。
 * 只移骨盆、不改任何關節角度，所以不是 IK：手、頭跟著身體一起移。
 */

interface Stance {
  /** 站姿時骨盆在人偶座標的位置（rig.ts 的 REST_OFFSET.pelvis）。 */
  pelvis: Vector3;
  /** 站姿時較低那隻腳踝的高度。 */
  ankleY: number;
  /** 站姿時兩腳踝的中點（只用 x、z）。 */
  ankleMid: Vector3;
}

let stance: Stance | null = null;

/**
 * 站姿的骨盆與腳踝位置，用一個沒擺姿勢的人偶（休息姿勢：所有關節不轉）量一次。
 * 不能用動作的第一幀量：划船的第一幀膝蓋已經彎了，拿它當標準，整個動作腳都會浮在地上（原型踩過）。
 */
export function restStance(): Readonly<Stance> {
  if (!stance) {
    const rig = createRig();
    rig.root.updateMatrixWorld(true);
    const [left, right] = anklesInFigure(rig);
    stance = {
      pelvis: rig.joints.pelvis.position.clone(),
      ankleY: Math.min(left.y, right.y),
      ankleMid: left.clone().add(right).multiplyScalar(0.5),
    };
  }
  return stance;
}

/**
 * 姿勢套好之後呼叫：照現在的關節角度移骨盆，讓腳踩回站姿的位置。回傳骨盆離站姿位置移了多少。
 * 每次都從站姿位置重算，重複呼叫不會累積。呼叫後人偶的 matrixWorld 是最新的。
 */
export function plantFeet(rig: Rig): Vector3 {
  const rest = restStance();
  const pelvis = rig.joints.pelvis;
  pelvis.position.copy(rest.pelvis);
  rig.root.updateMatrixWorld(true);
  const [left, right] = anklesInFigure(rig);
  const offset = new Vector3(
    rest.ankleMid.x - (left.x + right.x) / 2,
    rest.ankleY - Math.min(left.y, right.y),
    rest.ankleMid.z - (left.z + right.z) / 2,
  );
  pelvis.position.add(offset);
  rig.root.updateMatrixWorld(true);
  return offset;
}

/** 兩腳踝在人偶座標（rig.root 底下，不受轉台、拖曳的朝向影響）的位置；matrixWorld 要先更新。 */
function anklesInFigure(rig: Rig): [Vector3, Vector3] {
  const at = (name: 'left_ankle' | 'right_ankle') =>
    rig.root.worldToLocal(rig.joints[name].getWorldPosition(new Vector3()));
  return [at('left_ankle'), at('right_ankle')];
}
