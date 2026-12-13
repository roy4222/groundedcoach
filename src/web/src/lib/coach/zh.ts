import type { Lang } from '@/lib/i18n'

/**
 * 中文對照表：合約的代號和 label 都是英文，中文由前端照 key 對（SPEC「報告頁」）。即時頁、報告頁共用。
 * 新增規則、指標、步驟時補在這裡；`zh.test.ts` 會掃合約範例檔與 6 個動作的規則檔，列出對不到的 key。
 */
export const ZH = {
  /** 規則代號（rules.json 的 form_checks[].id）。 */
  rule: {
    upper_arm_swing: '上臂晃動',
    trunk_swing: '身體借力',
    elbow_flare: '手肘外飄',
    eccentric_fast: '下放太快',
    torso_upright: '上身太直',
    short_pull: '拉不夠高',
    shrug: '聳肩',
    depth_shallow: '蹲不夠深',
    trunk_lean: '上身前傾太多',
    hip_rise_first: '屁股先起來',
    raise_too_high: '舉太高',
    momentum: '甩動借力',
    elbow_bend_changes: '手肘角度一直變',
    no_lockout: '沒推到頂',
    uneven_arms: '兩手不平均',
    lean_back: '身體後仰',
    drift_forward: '往前飄',
    trunk_shin_parallel: '軀幹和小腿不平行',
    knee_valgus: '膝蓋內夾',
  },
  /** 指標 key：每一下與整組的指標（metrics、set_metrics），以及規則量的特徵（feature）。 */
  metric: {
    tempo_concentric_sec: '舉起時間',
    tempo_eccentric_sec: '下放時間',
    rom_deg: '幅度',
    rom_pct_of_first: '幅度（對第 1 下）',
    peak_velocity_deg_s: '最快角速度',
    peak_velocity_pct_of_first: '最快角速度（對第 1 下）',
    lr_diff_deg: '左右差',
    velocity_loss_pct: '速度流失',
    mean_rep_sec: '平均一下時間',
    upper_arm_range_deg: '上臂晃動角度',
    trunk_swing_deg: '身體擺動角度',
    shoulder_shift_norm: '肩膀位移',
    elbow_hip_dx_norm_max: '手肘離身體最遠',
    eccentric_sec: '下放時間',
    trunk_tilt_median: '上身傾角（中位數）',
    max_elbow_lift: '手肘拉起高度',
    shrug_norm: '聳肩幅度',
    min_thigh_angle: '大腿最低角度',
    max_trunk_tilt: '上身最大前傾',
    hip_shoulder_rise_ratio: '髖和肩上升比',
    max_elbow_height: '手肘最高高度',
    shoulder_rise: '肩膀上抬',
    elbow_range_deg: '手肘角度變化',
    top_arm_raise: '頂點手臂舉起角度',
    wrist_level_diff: '兩手高度差',
    lean_back_max_deg: '最大後仰角度',
    drift_forward_deg: '往前飄的角度',
    min_knee: '膝蓋最小角度',
    trunk_shin_diff_deg: '軀幹和小腿角度差',
    knee_ankle_ratio_min: '膝距和踝距比（最小）',
  },
  /** 角度 key（逐幀序列的 angles、angle_meta）。 */
  angle: {
    elbow_angle_left: '左手肘角度',
    elbow_angle_right: '右手肘角度',
    upper_arm_angle_left: '左上臂角度',
    upper_arm_angle_right: '右上臂角度',
    knee_angle_left: '左膝角度',
    knee_angle_right: '右膝角度',
    elbow_height_left: '左手肘高度',
    elbow_height_right: '右手肘高度',
    arm_raise_left: '左上臂抬起角度',
    arm_raise_right: '右上臂抬起角度',
    trunk_tilt: '軀幹傾角',
  },
  /** 動作階段（逐幀序列的 frames[].phase、reps[].phases[].name）；名稱照 Spec 的「舉起、頂點、下放、底部」。 */
  phase: { ascent: '舉起', top: '頂點', descent: '下放', bottom: '底部' },
  /** 步驟 id（trace.stages[].id、工作事件的 step_id）。 */
  stage: {
    upload: '上傳',
    ingest: '檢查影片',
    profile: '讀使用者資料',
    standards: '讀動作標準',
    vision: '影像分析',
    pose: '骨架',
    count: '計次',
    judge: '決策模型看關鍵幀',
    rest: '休息建議',
    coach: 'LLM 寫報告',
    verify: '查核',
    rep_checks: '逐下檢查',
    report_fallback: '報告保底',
    persist: '存檔',
    system1: '對照組（System 1）',
    system1_compare: '對照組（System 1）',
    retention: '清理過期檔案',
    done: '完成',
  },
  /** 沒計入的原因（reps[].reject_reason）。 */
  reject: {
    partial_range: '幅度不完整',
    low_confidence: '鏡頭看不清楚',
    outside_set: '組外的動作',
    too_fast: '太快',
    too_slow: '太慢',
    paused: '停頓',
  },
  /** 沒量到的原因（檢查列的 null_reason、指標的 null_reason、rule_checks 的 reason）。 */
  nullReason: {
    view_not_supported: '這個角度看不到',
    view_not_front: '要正面拍',
    joint_out_of_frame: '關節出了畫面',
    low_confidence: '鏡頭看不清楚',
    too_few_reps: '次數太少',
    compute_error: '計算失敗',
  },
  /** 查核狀態（verifier.status）。 */
  verifier: {
    verified: '已查核',
    rewritten: '查核後改寫',
    undecidable: '查核攔下',
  },
  /** 查核與比對的原因代號（verifier.reason_code、cross_check.reason_code）。 */
  reason: {
    rule_model_disagree: '規則和決策模型對不上',
    model_uncertain: '決策模型沒把握',
    model_cannot_see: '決策模型看不到',
    rule_cannot_see: '規則這一下量不到',
    view_not_supported: '這個角度看不到',
    evidence_below_threshold: '量到的值沒到門檻',
    evidence_crosses_threshold: '量到的值超過門檻，不能算做得好',
    reject_reason_as_rule: '把沒計入的原因當成規則',
    claim_against_sources: '句子和量到的結果方向相反',
    overclaim_reps: '句子說的下數比實際多',
    praise_with_flags: '有問題的下數不能只稱讚',
  },
  /** 規則和模型一致與否（cross_check.status）。 */
  cross: {
    agree: '規則和模型一致',
    disagree: '規則和模型不一致',
    rule_only: '只有規則',
    model_only: '只有模型',
    not_visible: '看不到',
    no_model_result: '模型沒結果',
  },
  /** 決策模型的選項（questions.json 的 criteria 鍵）。 */
  choice: {
    true: '是',
    false: '否',
    none: '沒有',
    slight: '輕微',
    large: '明顯',
    moderate: '中等',
    excessive: '過多',
    cannot_tell: '看不出來',
    in_frame: '都在畫面內',
    cut_off: '被畫面切到',
    full: '完整',
    partial: '不完整',
    still: '不動',
    swings: '有擺動',
    upright: '直立',
    about_45: '約 45 度',
    near_parallel: '接近平行',
    above_back: '高過背',
    level_with_back: '和背同高',
    below_back: '低於背',
    above_knee: '高過膝',
    level_with_knee: '和膝同高',
    below_knee: '低於膝',
    together: '一起起來',
    hips_first: '臀部先起來',
    stays_down: '肩膀沒抬',
    toward_ear: '往耳朵聳',
  },
  /** 程度（policy.level）。 */
  level: { beginner: '新手', intermediate: '中階', advanced: '進階' },
} satisfies Record<string, Record<string, string>>

export type ZhKind = keyof typeof ZH

/**
 * key → 顯示名稱。zh 查表；對不到（和 en）退回原文：呼叫端給的英文 label，沒有就是 key 本身。
 */
export function labelOf(kind: ZhKind, key: string, lang: Lang, fallback?: string | null): string {
  const table: Record<string, string> = ZH[kind]
  if (lang === 'zh' && Object.hasOwn(table, key)) return table[key]
  return fallback ?? key
}
