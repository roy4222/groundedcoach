import { defineStrings } from '@/lib/i18n'

/** 角度曲線與游標那一幀的數值。 */
export default defineStrings({
  en: {
    noData: 'No values for this angle in this set.',
    chartHint: 'Tap the curve to jump the video.',
    frameValues: 'At the cursor',
    jointHidden: 'Joint not visible in this frame',
    notMeasured: 'Not measured in this frame',
  },
  zh: {
    noData: '這一組沒有這個角度的數值。',
    chartHint: '點曲線，影片會跳過去。',
    frameValues: '游標這一幀',
    jointHidden: '這一幀看不到這個關節',
    notMeasured: '這一幀沒量到',
  },
})
