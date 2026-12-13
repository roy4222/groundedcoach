import { labelOf, ZH } from '@/lib/coach/zh'
import type { Lang } from '@/lib/i18n'

/**
 * 規則的顯示名稱（3D 示範頁「常見錯誤」一行，不露規則代號）：
 * - 中文：lib/coach/zh.ts 的規則對照表；表上沒有就用這個錯誤版自己的名稱（動作檔 errors[].name）。
 * - 英文：同報告檢查列的名稱（規則檔沒寫 label 時，後端 rep_checks._label 把代號底線換空格、首字大寫）。
 */
export function ruleName(ruleId: string, lang: Lang, ownName: string): string {
  if (lang === 'zh') return Object.hasOwn(ZH.rule, ruleId) ? labelOf('rule', ruleId, 'zh') : ownName
  const name = labelOf('rule', ruleId, 'en')
  return name.charAt(0).toUpperCase() + name.slice(1)
}
