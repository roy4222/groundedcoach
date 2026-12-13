import { defineStrings } from '@/lib/i18n'

export default defineStrings({
  en: {
    title: 'Real backend',
    hint: 'Used in Live mode. The phone talks to the backend entry directly. The access code stays in this browser only.',
    url: 'Backend URL',
    code: 'Access code',
    show: 'Show',
    test: 'Test connection',
    testing: 'Testing…',
    host: 'Connected: host {host}, commit {commit}, version {version}',
    codeOk: 'Access code accepted.',
    codeBad: 'Access code is wrong (the backend answered 401).',
    codeEmpty: 'No access code yet: uploads will be refused (401).',
    unreachable: "Can't reach {url}: {why}",
    badHealth: 'The backend answered, but not in the expected format: {why}',
  },
  zh: {
    title: '真後端',
    hint: '真後端模式用。手機直接打後端入口；示範碼只存在這個瀏覽器。',
    url: '後端網址',
    code: '示範碼',
    show: '顯示',
    test: '測試連線',
    testing: '測試中…',
    host: '連上了：主機 {host}、commit {commit}、版本 {version}',
    codeOk: '示範碼正確。',
    codeBad: '示範碼不對（後端回 401）。',
    codeEmpty: '還沒填示範碼：上傳會被擋（401）。',
    unreachable: '連不上 {url}：{why}',
    badHealth: '後端有回應，但格式不對：{why}',
  },
})
