import { useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import { PATHS, toPath } from '@/app/paths'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useLang, useStrings } from '@/lib/i18n'
import { type Issue, type Profile, ProfileInvalid, saveProfile } from './api'
import { AREAS, type Area, fieldOf, type FormValues, fromProfile, LEVELS, NUMBER_FIELDS, reason, SEXES, toDraft } from './draft'
import strings from './strings'

type Status = { kind: 'idle' | 'saving' | 'saved' } | { kind: 'invalid'; marked: boolean; other: Issue[] } | { kind: 'failed'; message: string }

/** 表單上有位置顯示原因的欄位（injuries 的補充說明另外是 `injury:<部位>`）。 */
const SLOTS = new Set(['nickname', 'level', 'sex', 'injuries', ...NUMBER_FIELDS])
const hasSlot = (field: string) => SLOTS.has(field) || field.startsWith('injury:')

/** 存好後連到「不屬於任何工作的 MCP 呼叫」那一頁（ROY-789）：存背景經 MCP 的 profile_save，稽核 job_id 是 null。
 * other 跟 agentlog 的 OTHER_LOG、後端 agent_log.OTHER_ID 同一個值（畫面之間不互相 import，見 app/paths.ts）。 */
const MCP_LOG = toPath(PATHS.agentLog, { jobId: 'other' })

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

  /** 改了值：存好的提示收掉，這個欄位上次的擋下原因也拿掉（改好的欄位不再標 aria-invalid）。 */
  const set = (patch: Partial<FormValues>, ...fields: string[]) => {
    setForm((f) => ({ ...f, ...patch }))
    if (status.kind === 'saved') setStatus({ kind: 'idle' })
    const keys = [...Object.keys(patch).filter((k) => k !== 'injuries'), ...fields]
    setErrors((es) => {
      if (!keys.some((k) => k in es)) return es
      const next = { ...es }
      for (const k of keys) delete next[k]
      return next
    })
  }
  const toggle = (area: Area, on: boolean) => {
    const injuries = { ...form.injuries }
    if (on) injuries[area] = ''
    else delete injuries[area]
    set({ injuries }, 'injuries', `injury:${area}`)
  }

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (status.kind === 'saving') return // 存檔中按 Enter 不重送
    // 瀏覽器認不得的數字（value 是空字串）：送出當下看輸入框的 validity，交給合約擋
    const inputs = e.currentTarget.elements
    const badInput = NUMBER_FIELDS.filter((f) => (inputs.namedItem(f) as HTMLInputElement | null)?.validity.badInput)
    const draft = toDraft(form, lang, badInput)
    setStatus({ kind: 'saving' })
    try {
      const saved = await saveProfile(props.userId, draft)
      setErrors({})
      setStatus({ kind: 'saved' })
      props.onSaved?.(saved)
    } catch (err) {
      if (!(err instanceof ProfileInvalid)) return setStatus({ kind: 'failed', message: (err as Error).message })
      const byField: Record<string, Issue[]> = {}
      const other: Issue[] = []
      for (const issue of err.issues) {
        const field = fieldOf(issue, draft)
        if (hasSlot(field)) (byField[field] ??= []).push(issue)
        else other.push(issue) // 表單上沒有位置的原因（例：lang、整筆），顯示在狀態列
      }
      setErrors(byField)
      setStatus({ kind: 'invalid', marked: Object.keys(byField).length > 0, other })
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
          onInput={(ev) => {
            // 認不得的數字（例：`1e`）value 停在空字串，onChange 不一定會觸發：這裡也算改過，收掉舊原因
            if (ev.currentTarget.validity.badInput) set({}, field)
          }}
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
              <Input name={`injury-note-${a}`} value={form.injuries[a]} onChange={(ev) => set({ injuries: { ...form.injuries, [a]: ev.target.value } }, `injury:${a}`)} className="h-(--gc-tap)" {...e.a11y} />
              {e.node}
            </label>
          )
        })}
        {injuries.node}
      </fieldset>

      <div className="flex min-h-6 flex-wrap items-baseline gap-x-(--gc-space-3) text-(length:--gc-text-sm)">
        <div role="status">
          {status.kind === 'saved' && <span className="text-(--gc-status-ok)">{t.saved}</span>}
          {status.kind === 'invalid' && (
            <span className="text-(--gc-status-fix)">
              {[
                status.marked && t.invalid,
                status.other.length > 0 &&
                  t.invalidOther.replace('{msg}', status.other.map((i) => `${i.path.join('.') || '—'}: ${reason(i, t)}`).join('; ')),
              ]
                .filter(Boolean)
                .join(' ')}
            </span>
          )}
          {status.kind === 'failed' && <span className="text-(--gc-status-fix)">{t.saveFailed.replace('{msg}', status.message)}</span>}
        </div>
        {/* 存好才給連結（失敗、被擋、改了值都收掉）；放在 status 外面，讀屏只念「已儲存」 */}
        {status.kind === 'saved' && (
          <Link to={MCP_LOG} data-testid="profile-mcp-log" className="text-(--gc-accent) underline-offset-2 hover:underline">
            {t.mcpLog} →
          </Link>
        )}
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
