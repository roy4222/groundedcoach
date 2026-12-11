import { defineStrings } from '@/lib/i18n'

/** 修前／修後對照（System 1 原文 vs 查核後的句子）的字串。 */
export default defineStrings({
  en: {
    title: 'Before / after checking',
    summary: 'The checker rewrote {rewritten} and removed {removed} sentence(s).',
    beforeTitle: 'Before: simple coach (not checked)',
    beforeNote: "What a coach with no checking said about the same set. Shown for comparison only; don't follow it.",
    model: 'Model: {model}',
    failed: 'The simple coach gave no answer: {error}',
    note: 'Note: {error}',
    afterTitle: 'After: checked advice',
    removed: 'Removed',
    rewrittenFrom: 'Was:',
  },
  zh: {
    title: '修前／修後對照',
    summary: '查核改寫 {rewritten} 句、刪除 {removed} 句。',
    beforeTitle: '修前：簡單教練（沒有查核）',
    beforeNote: '沒有查核的教練對同一組的說法，只拿來對照，不要照著做。',
    model: '模型：{model}',
    failed: '簡單教練沒有回答：{error}',
    note: '附註：{error}',
    afterTitle: '修後：查核過的建議',
    removed: '已刪除',
    rewrittenFrom: '原句：',
  },
})
