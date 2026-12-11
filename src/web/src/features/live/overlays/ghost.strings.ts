import { defineStrings } from '@/lib/i18n'

/** 即時畫面的標準姿勢疊圖（ghost.tsx）。完整說明跟分析畫面的標準姿勢圖層（D8e2）用同一句；畫面上只放一行短的。 */
export default defineStrings({
  en: {
    label: 'Standard pose',
    toggleOn: 'Standard pose: on',
    toggleOff: 'Standard pose: off',
    illustrative: 'Illustration only',
    illustrativeLong: 'Illustration only, not used to judge your form.',
    source: 'Source',
  },
  zh: {
    label: '標準姿勢',
    toggleOn: '標準姿勢：開',
    toggleOff: '標準姿勢：關',
    illustrative: '示意，不當判斷依據',
    illustrativeLong: '示意，不當判斷依據。',
    source: '出處',
  },
})
