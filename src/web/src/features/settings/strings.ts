import { defineStrings } from '@/lib/i18n'

export default defineStrings({
  en: {
    title: 'Settings',
    language: 'Language',
    languageHint: 'Interface language. Reports follow this too.',
    mode: 'Data source',
    modeHint: 'Takes effect right away and is kept after reload.',
    mode_mock_desc: 'Sample data from this site. Works offline from the backend.',
    mode_live_desc: 'The real analysis backend.',
    mode_replay_desc: 'Recorded runs from the real backend.',
    user: 'Your ID',
    userHint: 'No sign-in: this browser keeps a random ID for your history.',
    demo: 'For demos',
    demoHint: 'Data source, backend address, access code, and your ID.',
  },
  zh: {
    title: '設定',
    language: '介面語言',
    languageHint: '介面用的語言，報告也跟著換。',
    mode: '資料來源',
    modeHint: '馬上生效，重新整理後仍保留。',
    mode_mock_desc: '網站內建的範例資料，後端連不上也能用。',
    mode_live_desc: '真的分析後端。',
    mode_replay_desc: '播放真後端跑過的紀錄。',
    user: '你的代號',
    userHint: '不用登入：這個瀏覽器記一組隨機代號，用來存你的紀錄。',
    demo: '展示用',
    demoHint: '資料來源、後端位址、示範碼、你的代號。',
  },
})
