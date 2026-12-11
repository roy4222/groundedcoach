/**
 * 人偶的關節名稱與階層。之後的 3D 票（動作檔、播放）都用這份名稱。
 *
 * 命名跟後端姿勢關鍵點一致（`left_shoulder` 這種寫法），左右指人偶自己的左右。
 * 人偶預設面向 +z，所以它的左邊在 +x。
 */
export const JOINT_NAMES = [
  'pelvis',
  'spine',
  'chest',
  'head',
  'left_shoulder',
  'left_elbow',
  'left_wrist',
  'right_shoulder',
  'right_elbow',
  'right_wrist',
  'left_hip',
  'left_knee',
  'left_ankle',
  'right_hip',
  'right_knee',
  'right_ankle',
] as const;

export type JointName = (typeof JOINT_NAMES)[number];

/** 每個關節的上一層關節；`pelvis` 是最上層（掛在人偶根節點下）。 */
export const JOINT_PARENT: Readonly<Record<JointName, JointName | null>> = {
  pelvis: null,
  spine: 'pelvis',
  chest: 'spine',
  head: 'chest',
  left_shoulder: 'chest',
  left_elbow: 'left_shoulder',
  left_wrist: 'left_elbow',
  right_shoulder: 'chest',
  right_elbow: 'right_shoulder',
  right_wrist: 'right_elbow',
  left_hip: 'pelvis',
  left_knee: 'left_hip',
  left_ankle: 'left_knee',
  right_hip: 'pelvis',
  right_knee: 'right_hip',
  right_ankle: 'right_knee',
};
