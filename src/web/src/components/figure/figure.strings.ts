import { defineStrings } from '@/lib/i18n'

/** 選動作元件的字串。拍攝角度的鍵是 `view_<目錄的 camera.views 值>`。 */
export default defineStrings({
  en: {
    listLabel: 'Pick an exercise',
    loading: 'Loading exercises…',
    loadFailed: "Couldn't load the exercise list: {msg}",
    retry: 'Try again',
    none: 'No exercise is ready yet.',
    viewsLabel: 'Film from: ',
    viewSep: ' / ',
    view_front: 'Front',
    view_side: 'Side',
    view_34: '45° angle',
  },
  zh: {
    listLabel: '選一個動作',
    loading: '動作清單載入中…',
    loadFailed: '讀不到動作清單：{msg}',
    retry: '再試一次',
    none: '目前還沒有可以練的動作。',
    viewsLabel: '拍攝角度：',
    viewSep: '／',
    view_front: '正面',
    view_side: '側面',
    view_34: '斜 45°',
  },
})
