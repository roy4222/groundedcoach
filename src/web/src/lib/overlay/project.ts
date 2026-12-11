/**
 * 標準姿勢疊圖（D8e2）的投影：人偶的 3D 關節位置 → 2D。只用視角，不碰深度（疊圖是示意，不當判斷依據）。
 * 分析畫面和即時畫面（D8d5）用同一套。
 *
 * 人偶座標（D9a2 的 poseToJointPositions）：腳底 y = 0、+y 朝上、面向 +z、人偶的左邊在 +x。
 * 投影出來的 2D 是「人偶單位、y 朝下」，大小和位置由 alignToUser 對到本人身上。
 */

/** 3D 點；three.js 的 Vector3 直接可以用。 */
export type Vec3 = { readonly x: number; readonly y: number; readonly z: number }
export type Pt = { x: number; y: number }

/** 後端的視角（session 每一下的 view）；unknown 投影不了。 */
export type View = 'front' | 'side' | '34' | 'unknown'
export type KnownView = Exclude<View, 'unknown'>

/**
 * 鏡頭方向。yawDeg：0＝正對人偶（人偶的左邊在畫面右邊）、90＝看人偶的右側（人偶面向畫面右邊）、
 * 45＝斜前方（期中的「34」）；負的就是往另一邊轉。mirror：左右翻（自拍鏡像、或人面向另一邊）。
 */
export type Camera = { yawDeg: number; mirror: boolean }

/** 各視角的預設鏡頭（沒有本人的點可以判斷朝向時用）。 */
export const VIEW_CAMERA: Readonly<Record<KnownView, Camera>> = {
  front: { yawDeg: 0, mirror: false },
  side: { yawDeg: 90, mirror: false },
  '34': { yawDeg: 45, mirror: false },
}

/** 2D 姿勢：關節名稱 → 位置。名稱跟後端關鍵點一樣（left_shoulder…）；head 是人偶的脖子。 */
export type Pose2d = Record<string, Pt>

/**
 * 依視角把 3D 關節位置投影成 2D（正交投影，不算透視）。
 * 水平：x·cos(yaw) + z·sin(yaw)，鏡像時取負；垂直：−y（畫面 y 朝下）。
 */
export function projectPose(jointPositions: Readonly<Record<string, Vec3>>, view: KnownView | Camera): Pose2d {
  const cam = typeof view === 'string' ? VIEW_CAMERA[view] : view
  if (!cam) throw new RangeError(`投影不了這個視角：${String(view)}`)
  const yaw = (cam.yawDeg * Math.PI) / 180
  const cos = Math.cos(yaw)
  const sin = Math.sin(yaw)
  const flip = cam.mirror ? -1 : 1
  const out: Pose2d = {}
  for (const [name, p] of Object.entries(jointPositions)) out[name] = { x: flip * (p.x * cos + p.z * sin), y: -p.y }
  return out
}
