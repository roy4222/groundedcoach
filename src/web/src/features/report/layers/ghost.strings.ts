import { defineStrings } from '@/lib/i18n'

/** 標準姿勢圖層（ghost.tsx）的字串。{joints} 換成關節名稱、{name} 換成動作名稱、{date} 換成讀取日期。 */
export default defineStrings({
  en: {
    label: 'Standard pose',
    disclaimer: 'Illustration only, not used to judge your form.',
    source: 'Motion file: {name}. Source:',
    readAt: '(read {date})',
    reason_no_motion: 'There is no standard pose for this exercise yet.',
    reason_view_unknown: "The camera angle is unknown, so the standard pose isn't drawn here.",
    reason_out_of_frame: "Outside the picture: {joints}. The standard pose isn't drawn for this frame.",
    reason_low_confidence: "Not seen clearly: {joints}. The standard pose isn't drawn for this frame.",
    reason_too_small: 'You are too small in the picture to line up the standard pose.',
    reason_ghost_missing: "The standard pose is missing its hips or shoulders, so it isn't drawn.",
    left_hip: 'left hip',
    right_hip: 'right hip',
    left_shoulder: 'left shoulder',
    right_shoulder: 'right shoulder',
    and: ' and ',
  },
  zh: {
    label: '標準姿勢',
    disclaimer: '示意，不當判斷依據。',
    source: '動作檔：{name}。出處：',
    readAt: '（{date} 讀取）',
    reason_no_motion: '這個動作還沒有標準姿勢。',
    reason_view_unknown: '看不出拍攝角度，這裡不畫標準姿勢。',
    reason_out_of_frame: '{joints}在畫面外，這一幀不畫標準姿勢。',
    reason_low_confidence: '{joints}看不清楚，這一幀不畫標準姿勢。',
    reason_too_small: '人在畫面上太小，對不準標準姿勢。',
    reason_ghost_missing: '標準姿勢少了髖或肩，畫不出來。',
    left_hip: '左髖',
    right_hip: '右髖',
    left_shoulder: '左肩',
    right_shoulder: '右肩',
    and: '、',
  },
})
