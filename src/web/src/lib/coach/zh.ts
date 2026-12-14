import type { Lang } from '@/lib/i18n'

/**
 * 中文對照表：合約的代號和 label 都是英文，中文由前端照 key 對（SPEC「報告頁」）。即時頁、報告頁共用。
 * 新增規則、指標、步驟、查核代號時補在這裡；`zh.test.ts` 會掃合約範例檔、每個動作資料夾的規則檔和後端查核的原始碼，列出對不到的 key。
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
    shallow_bend: '手肘彎不夠',
    body_line_break: '身體沒成一直線',
    lunge_depth: '弓步蹲不夠低',
    front_knee_forward: '前膝太往前',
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
    min_elbow: '手肘最小角度',
    min_body_line: '身體直線最小角度',
    min_front_thigh_angle: '前腿大腿最低角度',
    front_shin_tilt_deg: '前腿小腿前傾角度',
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
    coach: '教練寫報告',
    verify: '查核',
    rep_checks: '逐下檢查',
    report_fallback: '報告保底',
    persist: '存檔',
    system1: '對照組（不查核的基準）',
    system1_compare: '對照組（不查核的基準）',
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
  /**
   * 查核與比對的原因代號（verifier.reason_code、cross_check.reason_code）。
   * 後端的來源見 zh.test.ts 的 backendReasonCodes：outcome.py、arbitration_table.json、`{查核項}_{裁定}`、agents 寫死的代號。
   */
  reason: {
    // C8 交叉查核（arbitration_table.json）
    rule_model_disagree: '規則和決策模型對不上',
    model_uncertain: '決策模型沒把握',
    model_cannot_see: '決策模型看不到',
    rule_cannot_see: '規則這一下量不到',
    claim_against_sources: '句子和量到的結果方向相反',
    // outcome.py 的細代號
    evidence_below_threshold: '量到的值沒到門檻',
    evidence_crosses_threshold: '量到的值超過門檻，不能算做得好',
    reject_reason_as_rule: '把沒計入的原因當成規則',
    // {查核項}_{裁定}：次數、看不到的項目、視角、規則、證據、稱讚、門檻、交叉查核
    count_contradicted: '句子說的次數和實際計次不同',
    count_unsupported: '句子說的次數沒有根據',
    count_unobservable: '這次的次數無法確認',
    unobservable_topic_contradicted: '句子講到這支影片看不到的項目',
    unobservable_topic_unsupported: '句子講到這支影片看不到的項目',
    unobservable_topic_unobservable: '句子講到這支影片看不到的項目',
    view_contradicted: '句子和拍攝角度對不上',
    view_unsupported: '這個拍攝角度沒辦法確認這句話',
    view_unobservable: '這個拍攝角度看不到這一項',
    rule_exists_contradicted: '句子引用的規則和這個動作對不上',
    rule_exists_unsupported: '句子引用的規則不在這個動作的規則裡',
    rule_exists_unobservable: '句子引用的規則這次量不到',
    evidence_contradicted: '句子的數字和量到的資料對不上',
    evidence_unsupported: '句子沒有附上量到的資料',
    evidence_unobservable: '句子用到的資料這次量不到',
    praise_contradicted: '有沒計入或有問題的下數，不能說做得完美',
    praise_unsupported: '稱讚沒有根據',
    praise_unobservable: '要稱讚的項目這次看不到',
    threshold_contradicted: '量到的值和句子說的方向相反',
    threshold_unsupported: '量到的值不足以支持這句話',
    threshold_unobservable: '門檻這一項這次量不到',
    cross_model_contradicted: '規則和決策模型的結果和句子相反',
    cross_model_unsupported: '規則和決策模型都沒支持這句話',
    cross_model_unobservable: '規則和決策模型都看不到這一項',
    // agents 寫死的代號
    not_in_candidates: '句子不在可以講的項目裡',
    not_verified: '這句還沒經過查核',
    // 合約範例檔用到的代號
    view_not_supported: '這個角度看不到',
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
 * 英文介面的對照（P2-11）：呼叫端沒給英文 label 時用（例：AI 教練欄的依據一行只有代號）。
 * 不在表上的代號由 labelOf 把底線換空格，英文介面不露 snake_case。
 */
export const EN: Partial<Record<ZhKind, Record<string, string>>> = {
  metric: {
    tempo_concentric_sec: 'lifting time',
    tempo_eccentric_sec: 'lowering time',
    rom_deg: 'range of motion',
    rom_pct_of_first: 'range vs rep 1',
    peak_velocity_deg_s: 'peak angular speed',
    peak_velocity_pct_of_first: 'peak angular speed vs rep 1',
    lr_diff_deg: 'left-right difference',
    velocity_loss_pct: 'speed loss',
    mean_rep_sec: 'average rep time',
    upper_arm_range_deg: 'upper-arm swing angle',
    trunk_swing_deg: 'body swing angle',
    shoulder_shift_norm: 'shoulder shift',
    elbow_hip_dx_norm_max: 'max elbow distance from body',
    eccentric_sec: 'lowering time',
    trunk_tilt_median: 'torso tilt (median)',
    max_elbow_lift: 'elbow lift height',
    shrug_norm: 'shrug amount',
    min_thigh_angle: 'lowest thigh angle',
    max_trunk_tilt: 'max forward lean',
    hip_shoulder_rise_ratio: 'hip-to-shoulder rise ratio',
    max_elbow_height: 'max elbow height',
    shoulder_rise: 'shoulder rise',
    elbow_range_deg: 'elbow angle change',
    top_arm_raise: 'arm raise at the top',
    wrist_level_diff: 'hand height difference',
    lean_back_max_deg: 'max lean-back angle',
    drift_forward_deg: 'forward drift angle',
    min_knee: 'smallest knee angle',
    trunk_shin_diff_deg: 'torso-shin angle difference',
    knee_ankle_ratio_min: 'knee-to-ankle width ratio (min)',
    min_elbow: 'smallest elbow angle',
    min_body_line: 'smallest body-line angle',
    min_front_thigh_angle: 'lowest front-thigh angle',
    front_shin_tilt_deg: 'front shin forward lean',
  },
  angle: {
    elbow_angle_left: 'Left elbow angle',
    elbow_angle_right: 'Right elbow angle',
    upper_arm_angle_left: 'Left upper arm angle',
    upper_arm_angle_right: 'Right upper arm angle',
    knee_angle_left: 'Left knee angle',
    knee_angle_right: 'Right knee angle',
    elbow_height_left: 'Left elbow height',
    elbow_height_right: 'Right elbow height',
    arm_raise_left: 'Left arm raise',
    arm_raise_right: 'Right arm raise',
    trunk_tilt: 'Torso lean',
  },
  reason: {
    rule_model_disagree: 'Rule and decision model disagree',
    model_uncertain: 'Decision model was unsure',
    model_cannot_see: "Decision model couldn't see it",
    rule_cannot_see: "Rule couldn't measure this rep",
    claim_against_sources: 'Sentence points the other way from the measurements',
    evidence_below_threshold: "Measured value didn't reach the threshold",
    evidence_crosses_threshold: 'Measured value crossed the threshold, so it is not a strength',
    reject_reason_as_rule: 'A reason for not counting a rep was used as a rule',
    count_contradicted: "Rep count in the sentence doesn't match the count",
    count_unsupported: 'Rep count in the sentence has no support',
    count_unobservable: "Rep count couldn't be confirmed",
    unobservable_topic_contradicted: "Sentence talks about something this video can't show",
    unobservable_topic_unsupported: "Sentence talks about something this video can't show",
    unobservable_topic_unobservable: "Sentence talks about something this video can't show",
    view_contradicted: "Sentence doesn't match the camera angle",
    view_unsupported: "This camera angle can't confirm the sentence",
    view_unobservable: "This camera angle can't show this",
    rule_exists_contradicted: "Rule in the sentence doesn't fit this exercise",
    rule_exists_unsupported: "Rule in the sentence isn't one of this exercise's rules",
    rule_exists_unobservable: "Rule in the sentence couldn't be measured this time",
    evidence_contradicted: "Numbers in the sentence don't match the measurements",
    evidence_unsupported: 'Sentence has no measured data attached',
    evidence_unobservable: "Data the sentence relies on couldn't be measured",
    praise_contradicted: "Some reps were flagged or not counted, so it can't be called perfect",
    praise_unsupported: 'Praise has no support',
    praise_unobservable: "What is praised can't be seen this time",
    threshold_contradicted: 'Measured value points the other way from the sentence',
    threshold_unsupported: "Measured value doesn't support the sentence",
    threshold_unobservable: "Threshold couldn't be measured this time",
    cross_model_contradicted: 'Rule and decision model point the other way from the sentence',
    cross_model_unsupported: "Neither the rule nor the decision model supports the sentence",
    cross_model_unobservable: "Neither the rule nor the decision model can see this",
    not_in_candidates: "Sentence isn't one of the items allowed for this set",
    not_verified: "This sentence hasn't been checked yet",
    view_not_supported: "This camera angle can't show this",
    overclaim_reps: 'Sentence claims more reps than were flagged',
    praise_with_flags: 'Flagged reps cannot get praise only',
  },
  nullReason: {
    view_not_supported: "this camera angle can't show it",
    view_not_front: 'needs a front view',
    joint_out_of_frame: 'a joint was out of frame',
    low_confidence: 'body not clearly visible',
    too_few_reps: 'too few reps',
    compute_error: "couldn't compute",
  },
  cross: {
    agree: 'Rule and model agree',
    disagree: 'Rule and model disagree',
    rule_only: 'Rule only',
    model_only: 'Model only',
    not_visible: "Can't see",
    no_model_result: 'No model result',
  },
  choice: {
    true: 'yes',
    false: 'no',
    cannot_tell: "can't tell",
    in_frame: 'all in frame',
    cut_off: 'cut off by the frame',
    about_45: 'about 45°',
    near_parallel: 'near parallel',
    above_back: 'above the back',
    level_with_back: 'level with the back',
    below_back: 'below the back',
    above_knee: 'above the knee',
    level_with_knee: 'level with the knee',
    below_knee: 'below the knee',
    hips_first: 'hips first',
    stays_down: 'shoulders stay down',
    toward_ear: 'shrugs toward the ear',
  },
}

/**
 * 看不到的項目（報告 cannot_judge[].topic）裡不是規則代號的那些：rules.json 的 unobservable、決策模型沒對到規則的題目。
 * 中文名稱同後端 verifier/templates.py 的 TOPIC_NAMES_ZH；`zh.test.ts` 會掃每個規則檔的 unobservable。
 */
export const TOPIC: Record<'zh' | 'en', Record<string, string>> = {
  zh: {
    wrist_flexion: '手腕彎曲',
    grip_type: '握法',
    scapular_elevation_detail: '肩胛上提的細節',
    load_kg: '負重（公斤）',
    spine_flexion: '脊椎彎曲',
    lower_back_rounding: '下背拱起',
    torso_rotation: '軀幹旋轉',
    heel_lift: '腳跟離地',
    toe_alignment: '腳尖方向',
    knee_valgus_from_side: '從側面看膝蓋內夾',
    dumbbell_rotation: '啞鈴轉動',
    elbow_flare_from_side: '從側面看手肘外張',
    whole_body_in_frame: '全身入鏡',
    arm_visible: '手臂看得到',
    top_range: '舉到頂',
    row_side_visible: '側面看得到划船動作',
    lower_body_visible: '下半身看得到',
    raise_visible: '側平舉看得到',
    press_visible: '肩推看得到',
  },
  en: {
    wrist_flexion: 'Wrist flexion',
    grip_type: 'Grip type',
    scapular_elevation_detail: 'Shoulder-blade elevation detail',
    load_kg: 'Load (kg)',
    spine_flexion: 'Spine flexion',
    lower_back_rounding: 'Lower-back rounding',
    torso_rotation: 'Torso rotation',
    heel_lift: 'Heel lift',
    toe_alignment: 'Toe direction',
    knee_valgus_from_side: 'Knees caving in (from the side)',
    dumbbell_rotation: 'Dumbbell rotation',
    elbow_flare_from_side: 'Elbows flaring out (from the side)',
    whole_body_in_frame: 'Whole body in frame',
    arm_visible: 'Arm visible',
    top_range: 'Reaching the top',
    row_side_visible: 'Row visible from the side',
    lower_body_visible: 'Lower body visible',
    raise_visible: 'Raise visible',
    press_visible: 'Press visible',
  },
}

/** `trunk_swing_deg` → `trunk swing deg`：英文介面最後的退路，不露底線。 */
const humanize = (key: string) => key.replace(/_+/g, ' ').trim()

/**
 * key → 顯示名稱。zh 查表；對不到退回原文：呼叫端給的英文 label，沒有就是 key 本身。
 * en：呼叫端給的英文 label → 英文對照表（EN）→ key 底線換空格。
 */
export function labelOf(kind: ZhKind, key: string, lang: Lang, fallback?: string | null): string {
  const table: Record<string, string> = ZH[kind]
  if (lang === 'zh' && Object.hasOwn(table, key)) return table[key]
  if (lang === 'en' && fallback == null) {
    const en = EN[kind]
    return en && Object.hasOwn(en, key) ? en[key] : humanize(key)
  }
  return fallback ?? key
}

/** 英文對照表有這個 key 才回（CheckRow 的原因一行：表上沒有時改寫「原因代號」）。 */
export function enLabel(kind: ZhKind, key: string): string | undefined {
  const en = EN[kind]
  return en && Object.hasOwn(en, key) ? en[key] : undefined
}

/**
 * 看不到的項目名稱：規則代號照規則表；其他照 TOPIC（中文不放英文，對不到寫「這一項」）；英文對不到時底線換空格。
 * fallback 是呼叫端找到的英文 label（例：同名檢查列的 label），英文介面優先用它。
 */
export function topicLabel(topic: string, lang: Lang, fallback?: string | null): string {
  if (lang === 'zh') {
    if (Object.hasOwn(ZH.rule, topic)) return labelOf('rule', topic, 'zh')
    return Object.hasOwn(TOPIC.zh, topic) ? TOPIC.zh[topic] : '這一項'
  }
  return fallback ?? (Object.hasOwn(TOPIC.en, topic) ? TOPIC.en[topic] : humanize(topic))
}

/** 步驟名（job 與 trace 的 stages[]）：中文照步驟 id 對表（後端多半只給 en），表上沒有才用後端的 zh，再沒有用 en。 */
export function stageLabel(stage: { id: string; name: { en: string; zh?: string } }, lang: Lang): string {
  if (lang !== 'zh') return stage.name.en
  return Object.hasOwn(ZH.stage, stage.id) ? ZH.stage[stage.id as keyof typeof ZH.stage] : (stage.name.zh ?? stage.name.en)
}
