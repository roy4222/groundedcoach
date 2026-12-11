import { InjuryArea, Level } from '@contracts/user_profile'
import type { Lang } from '@/lib/i18n'
import type { Issue, Profile, ProfileDraft } from './api'
import type strings from './strings'

/** 選項直接取合約的列舉：合約加了值，表單就多一個選項。 */
export const LEVELS = Level.options
export const AREAS = InjuryArea.options
export type Area = (typeof AREAS)[number]
export const SEXES = ['female', 'male', 'other'] as const

/** 表單上的值（數字欄先存字串，送出前才轉）。injuries：勾了的部位 → 補充說明。 */
export type FormValues = {
  nickname: string
  level: Profile['level']
  weekly_frequency: string
  sex: NonNullable<Profile['sex']> | ''
  height_cm: string
  weight_kg: string
  injuries: Partial<Record<Area, string>>
}

const str = (n: number | null) => (n === null ? '' : String(n))

export function fromProfile(p: Profile): FormValues {
  return {
    nickname: p.nickname ?? '',
    level: p.level,
    weekly_frequency: str(p.weekly_frequency),
    sex: p.sex ?? '',
    height_cm: str(p.height_cm),
    weight_kg: str(p.weight_kg),
    injuries: Object.fromEntries(p.injuries.map((i) => [i.area, i.note ?? ''])),
  }
}

export const NUMBER_FIELDS = ['weekly_frequency', 'height_cm', 'weight_kg'] as const
export type NumberField = (typeof NUMBER_FIELDS)[number]

/**
 * 表單值 → 合約的 ProfileUpdate。數字欄：空白＝不填（null）；其他照原樣轉數字，填錯（NaN、負數…）交給合約擋，
 * 這裡不另訂門檻。badInput：瀏覽器認不得的數字（例：`1e`、`-`），value 會是空字串；當成 NaN 交給合約擋，
 * 不要悄悄存成 null 蓋掉原本的值。
 */
export function toDraft(f: FormValues, lang: Lang, badInput: readonly NumberField[] = []): ProfileDraft {
  const num = (k: NumberField) => (badInput.includes(k) ? Number.NaN : f[k].trim() === '' ? null : Number(f[k]))
  return {
    nickname: f.nickname.trim() || null,
    level: f.level,
    weekly_frequency: num('weekly_frequency'),
    sex: f.sex || null,
    height_cm: num('height_cm'),
    weight_kg: num('weight_kg'),
    injuries: AREAS.filter((a) => f.injuries[a] !== undefined).map((area) => ({
      area,
      note: f.injuries[area]?.trim() || null,
    })),
    lang,
  }
}

/** 合約擋下的原因 → 欄位鍵（injuries 的補充說明對到 `injury:<部位>`）。 */
export function fieldOf(issue: Issue, draft: ProfileDraft): string {
  const [head, index] = issue.path
  if (head === 'injuries' && typeof index === 'number') return `injury:${draft.injuries[index]?.area}`
  return String(head ?? '')
}

type T = Record<keyof (typeof strings)['en'], string>

/** 把合約的擋下原因換成介面語言；數字門檻取自合約的 issue，不寫死。認不得的原因照合約原文顯示。 */
export function reason(issue: Issue, t: T): string {
  const fill = (s: string, n: unknown) => s.replace('{n}', String(n))
  switch (issue.code) {
    case 'invalid_type':
      if (issue.expected === 'int') return t.err_int
      if (issue.expected === 'number') return t.err_number
      break
    case 'too_small':
      if (issue.origin === 'number' || issue.origin === 'int') return fill(issue.inclusive ? t.err_ge : t.err_gt, issue.minimum)
      break
    case 'too_big':
      if (issue.origin === 'number' || issue.origin === 'int') return fill(issue.inclusive ? t.err_le : t.err_lt, issue.maximum)
      if (issue.origin === 'string') return fill(t.err_len, issue.maximum)
      break
  }
  return issue.message
}
