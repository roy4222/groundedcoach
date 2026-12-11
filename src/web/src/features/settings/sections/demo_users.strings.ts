import { defineStrings } from '@/lib/i18n'

export default defineStrings({
  en: {
    title: 'Demo users',
    hint: 'For demos: switch to a sample person to see how the app talks to them. Your own ID is kept and you can switch back.',
    own: 'Me',
    own_desc: 'Your own random ID on this browser.',
    demo_novice: 'Demo: beginner',
    demo_novice_desc: 'New to training, no injuries.',
    demo_injured: 'Demo: shoulder injury',
    demo_injured_desc: 'Intermediate, with a shoulder injury.',
    demo_advanced: 'Demo: advanced',
    demo_advanced_desc: 'Trains often, no injuries.',
  },
  zh: {
    title: '示範使用者',
    hint: '展示用：切到範例人物，看系統怎麼對他說話。你自己的代號會留著，可以切回來。',
    own: '我自己',
    own_desc: '這個瀏覽器上你自己的隨機代號。',
    demo_novice: '示範：新手',
    demo_novice_desc: '剛開始練，沒有傷病。',
    demo_injured: '示範：肩膀有傷',
    demo_injured_desc: '中階，肩膀受過傷。',
    demo_advanced: '示範：老手',
    demo_advanced_desc: '練很久，沒有傷病。',
  },
})
