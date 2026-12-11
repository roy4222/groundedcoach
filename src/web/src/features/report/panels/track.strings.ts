import { defineStrings } from '@/lib/i18n'

/** 「軌跡」面板（track.tsx）的字串。reason_<代號> 對 series.track.unavailable_reason；沒列的代號照原文顯示。 */
export default defineStrings({
  en: {
    title_wrist: 'Wrist path',
    title_dumbbell: 'Dumbbell path',
    hint: 'Turn on "Wrist path" under the video to see the line. Positions are relative to the picture, not lengths.',
    rep: 'Rep',
    ascent: 'Up (s)',
    descent: 'Down (s)',
    unavailable: 'Not provided',
    reason: 'Reason: {reason}',
    reason_not_implemented: 'the analysis does not produce a path yet.',
  },
  zh: {
    title_wrist: '手腕軌跡',
    title_dumbbell: '啞鈴軌跡',
    hint: '打開影片下方的「手腕軌跡」就看得到路線。位置是畫面上的相對位置，不是長度。',
    rep: '第幾下',
    ascent: '上升（秒）',
    descent: '下放（秒）',
    unavailable: '未提供',
    reason: '原因：{reason}',
    reason_not_implemented: '分析還沒有產生軌跡。',
  },
})
