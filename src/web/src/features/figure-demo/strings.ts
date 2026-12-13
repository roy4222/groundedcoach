import { defineStrings } from '@/lib/i18n'

/** 開發用展示頁 /dev/figure 的字串。 */
export default defineStrings({
  en: {
    title: '3D figure and exercise picker',
    intro: 'Dev only. Pick a card; the big figure switches to that exercise.',
    picked: 'Picked:',
    nothing: 'nothing yet',
    big: 'Big figure: tap to enlarge, drag to turn',
  },
  zh: {
    title: '3D 小人與選動作',
    intro: '只在開發模式。點一張卡，大小人就換成那個動作。',
    picked: '選到：',
    nothing: '還沒選',
    big: '大小人：點一下放大、拖曳轉角度',
  },
})
