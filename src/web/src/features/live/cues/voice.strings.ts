import { defineStrings } from '@/lib/i18n'

/** 語音提示的開關與唸出來的句子。{count} 換成次數。 */
export default defineStrings({
  en: {
    label: 'Voice cues',
    toggleOn: 'Voice: on',
    toggleOff: 'Voice: off',
    unsupported: 'No voice in this browser',
    spokenOn: 'Voice on',
    setDone: 'Set done. {count} reps.',
    blocked: 'Voice is off: it interrupted the camera on this phone. Cues stay on screen.',
  },
  zh: {
    label: '語音提示',
    toggleOn: '語音：開',
    toggleOff: '語音：關',
    unsupported: '這個瀏覽器不能講話',
    spokenOn: '語音開了',
    setDone: '這組結束，{count} 下。',
    blocked: '語音已關：在這支手機上會讓相機中斷。提示照樣顯示在畫面上。',
  },
})
