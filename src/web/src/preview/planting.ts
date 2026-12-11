import { Matrix4, Vector3 } from 'three';
import { FOOT, REST_OFFSET, type Rig } from './rig';

/**
 * 腳貼地（ROY-641）：姿勢算完後平移整個人偶（pelvis 相對根節點的位置），讓比較低的那隻腳的腳底回到 y = 0、
 * 腳踝回到站姿時的前後左右位置（不會滑）。不做通用的反向運動學：關節角度照動作檔，只移整個身體。
 *
 * 站姿時兩隻腳本來就在原位，平移是 0，所以腿沒動的動作（彎舉、肩推、側平舉）跟以前一樣。
 * 深蹲、划船這種彎髖彎膝的動作，骨盆會往下、往後，看起來像真的蹲下去。
 * 限制：每一張都重新挑「比較低的那隻腳」；弓步、走路這種兩腳輪流著地的動作，換腳那一刻身體會跳一下（目前的動作都兩腳對稱）。
 */
export function plantFeet(rig: Rig): void {
  const pelvis = rig.joints.pelvis;
  pelvis.position.copy(REST_OFFSET.pelvis);
  const lowest = footContacts(rig).reduce((a, b) => (b.sole < a.sole ? b : a));
  const rest = restAnkle(lowest.side);
  pelvis.position.x -= lowest.ankle.x - rest.x;
  pelvis.position.y -= lowest.sole;
  pelvis.position.z -= lowest.ankle.z - rest.z;
  pelvis.updateMatrix();
}

export interface FootContact {
  side: 'left' | 'right';
  /** 腳底最低點的高度（人偶座標，y = 0 是地面）。 */
  sole: number;
  /** 腳踝的位置（人偶座標：面向 +z、左邊 +x）。 */
  ankle: Vector3;
  /** 腳掌朝哪裡（腳跟→腳尖的單位向量，人偶座標）；平踩在地上時 y 是 0。 */
  toe: Vector3;
}

const ankleToFigure = new Matrix4();

/** 兩隻腳各自的腳底高度與腳踝位置（人偶座標，不看根節點怎麼轉）。只讀關節的位置與旋轉，不必先更新世界矩陣。 */
export function footContacts(rig: Rig): FootContact[] {
  return (['left', 'right'] as const).map((side) => {
    // 人偶座標 = pelvis · hip · knee · ankle（各關節相對上一層的矩陣）。
    ankleToFigure.identity();
    for (const name of ['pelvis', `${side}_hip`, `${side}_knee`, `${side}_ankle`] as const) {
      const joint = rig.joints[name];
      joint.updateMatrix();
      ankleToFigure.multiply(joint.matrix);
    }
    // 膠囊的最低點＝兩端半球球心比較低的那個，再往下一個半徑。
    const heel = new Vector3(0, 0, FOOT.centerZ - FOOT.length / 2).applyMatrix4(ankleToFigure);
    const tip = new Vector3(0, 0, FOOT.centerZ + FOOT.length / 2).applyMatrix4(ankleToFigure);
    return {
      side,
      sole: Math.min(heel.y, tip.y) - FOOT.radius,
      ankle: new Vector3().applyMatrix4(ankleToFigure),
      toe: tip.sub(heel).normalize(),
    };
  });
}

/** 站姿時腳踝的位置（人偶座標）：一路往上加各關節的位移。 */
function restAnkle(side: 'left' | 'right'): Vector3 {
  return (['pelvis', `${side}_hip`, `${side}_knee`, `${side}_ankle`] as const).reduce(
    (sum, name) => sum.add(REST_OFFSET[name]),
    new Vector3(),
  );
}
