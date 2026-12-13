import { defineStrings } from '@/lib/i18n'

/** 共用 HUD 元件（components/hud）。動作名、規則名、句子內容由呼叫端給，不在這裡。 */
export default defineStrings({
  en: {
    coach: 'AI coach',
    coachEmpty: 'No advice yet',
    verdict_verified: 'Verified',
    verdict_rewritten: 'Rewritten after check',
    verdict_blocked: 'Blocked by check',
    rep: 'Rep {n}',
    repsEmpty: 'No finished reps yet',
    curve: 'Angle curve',
    live: 'Live',
    now: 'Now',
    unseen: 'Not visible',
    wait: 'Waiting',
    details: 'Details',
  },
  zh: {
    coach: 'AI 教練',
    coachEmpty: '還沒有建議',
    verdict_verified: '已查核',
    verdict_rewritten: '查核後改寫',
    verdict_blocked: '查核攔下',
    rep: '第 {n} 下',
    repsEmpty: '還沒有完成的次數',
    curve: '角度曲線',
    live: '即時',
    now: '現在',
    unseen: '看不到',
    wait: '等待',
    details: '細節',
  },
})
