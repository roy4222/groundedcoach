/** PROTOTYPE：接真後端用的小工具（沿用正式的 api client 與合約驗證），以及畫面用的中文對照。 */
import { useEffect, useRef, useState } from 'react'
import { uploadWithProgress } from '@/lib/api/client'
import { currentSource } from '@/lib/api/source'
import { pollJob, type Job } from '@/lib/api/useJob'
import { getSetting, setSetting } from '@/lib/settings'

/** 原型固定用同一個示範使用者，大家看到同一份紀錄 */
export const PROTO_USER = 'proto_demo'

/** 原型一律打真後端（同源 /api，經 Tailscale 8450 轉到 Mac mini 的 8081） */
export function ensureLive() {
  if (getSetting('mode') !== 'live') setSetting('mode', 'live')
}

export const mediaUrl = (path: string) => (path.startsWith('/api/') ? currentSource().base() + path : path)

export const STAGE_ZH: Record<string, string> = {
  upload: '上傳',
  ingest: '轉檔',
  profile: '讀背景',
  standards: '讀標準',
  vision: '骨架（MediaPipe）',
  pose: '姿勢點',
  count: '計次',
  judge: '決策模型看關鍵幀',
  rest: '休息建議',
  coach: 'LLM 寫報告',
  verify: '查核',
  rep_checks: '逐下檢查',
  report_fallback: '報告保底',
  persist: '存檔',
  system1_compare: '對照組（System 1）',
  retention: '清理',
}

export const ANGLE_ZH: Record<string, string> = {
  elbow_angle_left: '左手肘角度',
  elbow_angle_right: '右手肘角度',
  upper_arm_angle_left: '左上臂角度',
  upper_arm_angle_right: '右上臂角度',
  trunk_tilt: '軀幹傾角',
  knee_angle_left: '左膝角度',
  knee_angle_right: '右膝角度',
  hip_angle_left: '左髖角度',
  hip_angle_right: '右髖角度',
  shoulder_abduction_left: '左手臂外展',
  shoulder_abduction_right: '右手臂外展',
}

/** 規則代號 → 中文（後端檢查列的 label 目前是英文） */
export const RULE_ZH: Record<string, string> = {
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
}

export const UNIT_TEXT: Record<string, string> = { deg: '°', sec: ' s', s: ' s', pct: '%', pct_of_first_rep: '%', deg_per_sec: '°/s', ratio: '' }

export const METRIC_ZH: Record<string, string> = {
  peak_velocity_deg_s: '最快角速度',
  peak_velocity_pct_of_first: '速度（對第 1 下）',
  rom_deg: '幅度',
  rom_pct_of_first: '幅度（對第 1 下）',
  lr_diff_deg: '左右差',
  tempo_concentric_sec: '舉起時間',
  tempo_eccentric_sec: '下放時間',
  peak_velocity: '最快速度',
  velocity_loss_pct: '速度流失',
  mean_rep_sec: '平均一下',
}

export const CROSS_ZH: Record<string, string> = {
  agree: '規則和模型一致',
  disagree: '規則和模型不一致，不講',
  rule_only: '只有規則',
  model_only: '只有模型',
  not_visible: '看不到',
  no_model_result: '模型沒結果',
}

export const VERIFIER_ZH: Record<string, string> = { verified: '已查核', rewritten: '查核後改寫', undecidable: '查核攔下' }

export const PHASE_ZH: Record<string, string> = {
  ascent: '舉起',
  top: '頂點',
  descent: '下放',
  bottom: '底部',
}

export const REJECT_ZH: Record<string, string> = {
  partial_range: '幅度不完整',
  low_confidence: '鏡頭看不清楚',
  outside_set: '組外的動作',
  too_fast: '太快',
  too_short: '太短',
}

export type FlowState =
  | { phase: 'idle' }
  | { phase: 'uploading'; progress: number }
  | { phase: 'running'; job: Job | null }
  | { phase: 'done'; job: Job; sessionId: string }
  | { phase: 'failed'; message: string; job?: Job | null }

/** 上傳一段影片 → 追蹤分析每一步 → 拿到 session_id */
export function useAnalyzeFlow() {
  const [state, setState] = useState<FlowState>({ phase: 'idle' })
  const stop = useRef<(() => void) | null>(null)
  useEffect(() => () => stop.current?.(), [])
  const start = async (file: Blob, exercise: string) => {
    ensureLive()
    stop.current?.()
    setState({ phase: 'uploading', progress: 0 })
    try {
      const { job_id } = await uploadWithProgress(
        file,
        { exercise, user_id: PROTO_USER, lang: 'zh', consent_cloud: true },
        (f) => setState({ phase: 'uploading', progress: f }),
      )
      setState({ phase: 'running', job: null })
      stop.current = pollJob(job_id, ({ job, error }) => {
        // 暫時連不上時 pollJob 會自己重試；這裡只顯示最後一次的狀態
        if (error) return setState({ phase: 'running', job })
        if (!job) return
        if (job.state === 'done' && job.session_id) {
          stop.current?.()
          setState({ phase: 'done', job, sessionId: job.session_id })
        } else if (job.state === 'failed') {
          stop.current?.()
          setState({ phase: 'failed', message: job.error?.message ?? '分析失敗', job })
        } else setState({ phase: 'running', job })
      })
    } catch (e) {
      setState({ phase: 'failed', message: e instanceof Error ? e.message : String(e) })
    }
  }
  return { state, start, reset: () => setState({ phase: 'idle' }) }
}
