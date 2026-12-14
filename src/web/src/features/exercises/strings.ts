import { defineStrings } from '@/lib/i18n'

/**
 * 動作庫（/exercises）。拍攝角度的鍵是 `view_<目錄的 camera.views 值>`。
 * `ex_<動作 id>`：目錄的名稱就是代號時（後端沒有 catalog.json 的動作，例 squat、wall_push_up、lunge）才用。
 */
export default defineStrings({
  en: {
    title: 'Exercises',
    sub: '{n} exercises · tap a figure to enlarge, drag to turn',
    loading: 'Loading exercises…',
    loadFailed: "Couldn't load the exercise list: {msg}",
    retry: 'Try again',
    none: 'No exercise is listed yet.',
    viewsLabel: 'Film from: ',
    viewSep: ' / ',
    view_front: 'Front',
    view_side: 'Side',
    view_34: '45° angle',
    errors: 'Common mistakes',
    live: 'Live',
    upload: 'Upload',
    soon: 'Coming soon',
    soonBody: 'Not checked yet. No live or upload for now.',
    more: 'Key points and filming tips',
    ex_squat: 'Squat',
    ex_wall_push_up: 'Wall push-up',
    ex_lunge: 'Lunge',
  },
  zh: {
    title: '動作庫',
    sub: '{n} 個動作 · 點小人放大、拖曳轉角度',
    loading: '動作清單載入中…',
    loadFailed: '讀不到動作清單：{msg}',
    retry: '再試一次',
    none: '目前還沒有動作。',
    viewsLabel: '拍攝角度：',
    viewSep: '／',
    view_front: '正面',
    view_side: '側面',
    view_34: '斜 45°',
    errors: '常見錯誤',
    live: '即時',
    upload: '上傳',
    soon: '即將推出',
    soonBody: '還不能檢查，暫時不能即時或上傳。',
    more: '要領與拍法',
    ex_squat: '深蹲',
    ex_wall_push_up: '扶牆挺身',
    ex_lunge: '弓箭步',
  },
})
