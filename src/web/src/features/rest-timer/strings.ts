import { defineStrings } from '@/lib/i18n'

/** 組間休息倒數（全域浮層）。`{sec}` 由畫面換成秒數。 */
export default defineStrings({
  en: {
    region: 'Rest timer',
    resting: 'Rest',
    paused: 'Rest · paused',
    remaining: 'Rest time left',
    minus: '−{sec} s',
    plus: '+{sec} s',
    minusLabel: 'Rest {sec} seconds less',
    plusLabel: 'Rest {sec} seconds more',
    close: 'Close rest timer',
    done: 'Rest is over — start your next set',
    startRest: 'Start rest',
    startRestHint: 'Finished a set?',
  },
  zh: {
    region: '休息倒數',
    resting: '休息',
    paused: '休息・暫停中',
    remaining: '休息剩下',
    minus: '−{sec} 秒',
    plus: '+{sec} 秒',
    minusLabel: '少休息 {sec} 秒',
    plusLabel: '多休息 {sec} 秒',
    close: '關掉休息倒數',
    done: '休息結束，開始下一組',
    startRest: '開始休息',
    startRestHint: '做完一組了？',
  },
})
