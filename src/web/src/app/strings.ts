import { defineStrings } from '@/lib/i18n'

/** 外殼（頁首、首頁框架、狀態標籤）的字串。 */
export default defineStrings({
  en: {
    appName: 'GroundedCoach',
    tagline: 'Your AI form coach, grounded in sources',
    homeTitle: 'Train with feedback you can check',
    homeIntro: 'Pick an exercise, record a set, and see what to fix — every claim comes with its source.',
    legendTitle: 'How to read results',
    status_ok: 'Looks good',
    status_fix: 'Needs fixing',
    status_unknown: "Can't tell",
    modeLabel: 'Data source',
    mode_mock: 'Mock',
    mode_live: 'Live',
    mode_replay: 'Replay',
    navLabel: 'Main',
    navHome: 'Home',
    loading: 'Loading…',
  },
  zh: {
    appName: 'GroundedCoach',
    tagline: '有出處的 AI 動作教練',
    homeTitle: '練完就看得到、查得到的回饋',
    homeIntro: '選一個動作、錄一組，看哪裡要改；每一句建議都附出處。',
    legendTitle: '結果怎麼看',
    status_ok: '沒問題',
    status_fix: '要改',
    status_unknown: '無法判斷',
    modeLabel: '資料來源',
    mode_mock: '假資料',
    mode_live: '真後端',
    mode_replay: '重播',
    navLabel: '主選單',
    navHome: '首頁',
    loading: '載入中…',
  },
})
