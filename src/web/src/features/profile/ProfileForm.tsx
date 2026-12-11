import { useState, type FormEvent, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useLang, useStrings } from '@/lib/i18n'
import { type Issue, type Profile, ProfileInvalid, saveProfile } from './api'
import { AREAS, type Area, fieldOf, type FormValues, fromProfile, LEVELS, reason, SEXES, toDraft } from './draft'
import strings from './strings'

type Status = { kind: 'idle' | 'saving' | 'saved' | 'invalid' } | { kind: 'failed'; message: string }

const box = 'rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface)'
const pill = `${box} flex min-h-(--gc-tap) cursor-pointer items-center gap-(--gc-space-2) px-(--gc-space-3) has-checked:border-(--gc-accent)`

/**
 * 背景表單（首次填寫的浮層與背景頁共用）。驗證不在按鈕上：送出一律經 saveProfile，用合約的 Zod 驗，
 * 不合就不送 PUT，逐欄顯示原因。
 */
export function ProfileForm(props: { userId: string; profile: Profile; onSaved?: (p: Profile) => void; secondary?: ReactNode }) {
  const t = useStrings(strings)
  const lang = useLang()
  const [form, setForm] = useState<FormValues>(() => fromProfile(props.profile))
  const [errors, setErrors] = useState<Record<string, Issue[]>>({})
  const [status, setStatus] = useState<Status>({ kind: 'idle' })

  const set = (patch: Partial<FormValues>) => {
    setForm((f) => ({ ...f, ...patch }))
    if (status.kind === 'saved') setStatus({ kind: 'idle' })
  }
  const toggle = (area: Area, on: boolean) => {
    const injuries = { ...form.injuries }
    if (on) injuries[area] = ''
    else delete injuries[area]
    set({ injuries })
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (status.kind === 'saving') return // 存檔中按 Enter 不重送
    const draft = toDraft(form, lang)
    setStatus({ kind: 'saving' })
    try {
      const saved = await saveProfile(props.userId, draft)
      setErrors({})
      setStatus({ kind: 'saved' })
      props.onSaved?.(saved)
    } catch (err) {
      if (!(err instanceof ProfileInvalid)) return setStatus({ kind: 'failed', message: (err as Error).message })
      const byField: Record<string, Issue[]> = {}
      for (const issue of err.issues) (byField[fieldOf(issue, draft)] ??= []).push(issue)
      setErrors(byField)
      setStatus({ kind: 'invalid' })
    }
  }

  /** 欄位底下的擋下原因；有原因時輸入框標 aria-invalid、用 aria-describedby 指過來。 */
  const err = (field: string) => {
    const list = errors[field]
    const id = `profile-${field.replace(':', '-')}-error`
    const a11y = list ? { 'aria-invalid': true, 'aria-describedby': id } : { 'aria-describedby': undefined }
    const node = list && (
      <p id={id} data-error-for={field} className="text-(length:--gc-text-sm) text-(--gc-status-fix)">
        {list.map((i) => reason(i, t)).join(' ')}
      </p>
    )
    return { a11y, node }
  }

  const numberField = (field: 'weekly_frequency' | 'height_cm' | 'weight_kg', inputMode: 'numeric' | 'decimal') => {
    const e = err(field)
    return (
      <label className="flex flex-col gap-(--gc-space-1)">
        <span className="font-medium">{t[field]}</span>
        <Input
          name={field}
          type="number"
          inputMode={inputMode}
          step="any"
          value={form[field]}
          onChange={(ev) => set({ [field]: ev.target.value })}
          className="h-(--gc-tap)"
          {...e.a11y}
        />
        {e.node}
      </label>
    )
  }

  const nick = err('nickname')
  const level = err('level')
  const sex = err('sex')
  const injuries = err('injuries')

  return (
    <form noValidate onSubmit={submit} className="flex flex-col gap-(--gc-space-4)" aria-label={t.title}>
      <p data-testid="profile-why" className={`${box} p-(--gc-space-3) text-(length:--gc-text-sm) text-(--gc-muted)`}>
        {t.why}
      </p>

      <label className="flex flex-col gap-(--gc-space-1)">
        <span className="font-medium">
          {t.nickname} <span className="text-(--gc-muted)">({t.optional})</span>
        </span>
        <Input name="nickname" value={form.nickname} onChange={(e) => set({ nickname: e.target.value })} className="h-(--gc-tap)" {...nick.a11y} />
        {nick.node}
      </label>

      <fieldset className="flex flex-col gap-(--gc-space-2)" aria-describedby={level.a11y['aria-describedby']}>
        <legend className="mb-(--gc-space-1) font-medium">{t.level}</legend>
        <div className="flex flex-wrap gap-(--gc-space-2)">
          {LEVELS.map((v) => (
            <label key={v} className={`${pill} grow`}>
              <input type="radio" name="level" value={v} checked={form.level === v} onChange={() => set({ level: v })} className="accent-(--gc-accent)" />
              {t[`level_${v}`]}
            </label>
          ))}
        </div>
        {level.node}
      </fieldset>

      {numberField('weekly_frequency', 'numeric')}

      <fieldset className="flex flex-col gap-(--gc-space-2)" aria-describedby={sex.a11y['aria-describedby']}>
        <legend className="mb-(--gc-space-1) font-medium">
          {t.sex} <span className="text-(--gc-muted)">({t.optional})</span>
        </legend>
        <div className="grid grid-cols-2 gap-(--gc-space-2)">
          {(['', ...SEXES] as const).map((v) => (
            <label key={v || 'none'} className={pill}>
              <input type="radio" name="sex" value={v} checked={form.sex === v} onChange={() => set({ sex: v })} className="accent-(--gc-accent)" />
              {t[`sex_${v || 'none'}`]}
            </label>
          ))}
        </div>
        {sex.node}
      </fieldset>

      <div className="grid grid-cols-2 gap-(--gc-space-3)">
        {numberField('height_cm', 'decimal')}
        {numberField('weight_kg', 'decimal')}
      </div>

      <fieldset className="flex flex-col gap-(--gc-space-2)" aria-describedby={injuries.a11y['aria-describedby']}>
        <legend className="mb-(--gc-space-1) font-medium">
          {t.injuries} <span className="text-(--gc-muted)">({t.optional})</span>
        </legend>
        <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.injuriesHint}</p>
        <div className="grid grid-cols-2 gap-(--gc-space-2)">
          {AREAS.map((a) => (
            <label key={a} className={pill}>
              <input type="checkbox" name="injury" value={a} checked={form.injuries[a] !== undefined} onChange={(e) => toggle(a, e.target.checked)} className="accent-(--gc-accent)" />
              {t[`injury_${a}`]}
            </label>
          ))}
        </div>
        {AREAS.filter((a) => form.injuries[a] !== undefined).map((a) => {
          const e = err(`injury:${a}`)
          return (
            <label key={a} className="flex flex-col gap-(--gc-space-1)">
              <span className="text-(length:--gc-text-sm)">{t.injuryNote.replace('{area}', t[`injury_${a}`])}</span>
              <Input name={`injury-note-${a}`} value={form.injuries[a]} onChange={(ev) => set({ injuries: { ...form.injuries, [a]: ev.target.value } })} className="h-(--gc-tap)" {...e.a11y} />
              {e.node}
            </label>
          )
        })}
        {injuries.node}
      </fieldset>

      <div role="status" className="min-h-6 text-(length:--gc-text-sm)">
        {status.kind === 'saved' && <span className="text-(--gc-status-ok)">{t.saved}</span>}
        {status.kind === 'invalid' && <span className="text-(--gc-status-fix)">{t.invalid}</span>}
        {status.kind === 'failed' && <span className="text-(--gc-status-fix)">{t.saveFailed.replace('{msg}', status.message)}</span>}
      </div>
      <div className="flex flex-wrap justify-end gap-(--gc-space-2)">
        {props.secondary}
        <Button type="submit" size="lg" disabled={status.kind === 'saving'} className="min-h-(--gc-tap) px-(--gc-space-6)">
          {status.kind === 'saving' ? t.saving : t.save}
        </Button>
      </div>
    </form>
  )
}
