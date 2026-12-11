import { defineStrings } from '@/lib/i18n'

export default defineStrings({
  en: {
    pick: 'Pick an exercise',
    pickHint: 'Choose what you are training first. The app does not guess the exercise for you.',
    available: 'Ready to train',
    comingSoon: 'Coming soon',
    soonBadge: 'Coming soon',
    summary: '{cues} key points · {errors} common mistakes',
    noneAvailable: 'No exercise is ready yet.',
    loading: 'Loading exercises…',
    loadFailed: "Couldn't load the exercise list: {msg}",
    retry: 'Try again',
  },
  zh: {
    pick: '選一個動作',
    pickHint: '先選你要練的動作，系統不會自動幫你認動作。',
    available: '可以練',
    comingSoon: '即將推出',
    soonBadge: '即將推出',
    summary: '{cues} 個要領 · {errors} 個常見錯誤',
    noneAvailable: '目前還沒有可以練的動作。',
    loading: '動作清單載入中…',
    loadFailed: '讀不到動作清單：{msg}',
    retry: '再試一次',
  },
})
