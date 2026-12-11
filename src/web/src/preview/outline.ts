import {
  BackSide,
  type BufferGeometry,
  CapsuleGeometry,
  CylinderGeometry,
  Mesh,
  MeshBasicMaterial,
  SphereGeometry,
} from 'three';

/** 描邊粗細（世界單位）。人偶約 2.2 單位高，480 px 畫面上約 5 px、240 px 上約 2.5 px。 */
export const OUTLINE_WIDTH = 0.03;
export const OUTLINE_COLOR = 0x141414;

/**
 * 身體部位的形狀。用參數描述而不是直接給幾何，描邊才能用「同型幾何、半徑加一點」重做一份。
 * capsule 與 cylinder 都沿本地 y 軸；height 是中段長度（r187 的 CapsuleGeometry 參數名）。
 */
export type PartShape =
  | { kind: 'sphere'; radius: number }
  | { kind: 'capsule'; radius: number; height: number }
  | { kind: 'cylinder'; radius: number; height: number };

/** 照形狀建幾何；grow > 0 時每個方向都外擴 grow，描邊殼用。 */
export function shapeGeometry(shape: PartShape, grow = 0): BufferGeometry {
  switch (shape.kind) {
    case 'sphere':
      return new SphereGeometry(shape.radius + grow, 28, 18);
    case 'capsule':
      // 半徑加大後兩端的半球也跟著外擴，中段長度不用改。
      return new CapsuleGeometry(shape.radius + grow, shape.height, 8, 20);
    case 'cylinder':
      return new CylinderGeometry(
        shape.radius + grow,
        shape.radius + grow,
        shape.height + 2 * grow,
        28,
      );
  }
}

/** 描邊殼的材質：只畫背面、不受光、純黑。整個人偶共用一個。 */
export function createOutlineMaterial(): MeshBasicMaterial {
  return new MeshBasicMaterial({ color: OUTLINE_COLOR, side: BackSide });
}

/**
 * 反轉外殼描邊：在本體旁邊放一個同型、外擴 width 的殼，只畫背面。
 * 殼的正面被剔除，只剩本體輪廓外的一圈黑邊看得見。
 */
export function addOutlineHull(
  fill: Mesh,
  shape: PartShape,
  material: MeshBasicMaterial,
  width = OUTLINE_WIDTH,
): Mesh {
  const hull = new Mesh(shapeGeometry(shape, width), material);
  hull.name = `${fill.name}_outline`;
  hull.position.copy(fill.position);
  hull.quaternion.copy(fill.quaternion);
  hull.scale.copy(fill.scale);
  fill.parent?.add(hull);
  return hull;
}
