import type { ReactNode } from 'react'

/** 設定區塊的外框：標題＋說明＋內容。 */
export function Section({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return (
    <fieldset className="flex flex-col gap-(--gc-space-2)">
      <legend className="mb-(--gc-space-1) text-(length:--gc-text-lg) font-semibold">{title}</legend>
      <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{hint}</p>
      {children}
    </fieldset>
  )
}

/** 單選清單：原生 radio，手機上整列都可點。 */
export function Choice<V extends string>(props: {
  name: string
  value: V
  options: { value: V; label: string; description?: string }[]
  onChange: (value: V) => void
}) {
  return (
    <div className="flex flex-col gap-(--gc-space-2)">
      {props.options.map((o) => (
        <label
          key={o.value}
          className="flex min-h-(--gc-tap) cursor-pointer items-start gap-(--gc-space-3) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-3) has-checked:border-(--gc-accent)"
        >
          <input
            type="radio"
            name={props.name}
            value={o.value}
            checked={props.value === o.value}
            onChange={() => props.onChange(o.value)}
            className="mt-1 accent-(--gc-accent)"
          />
          <span className="flex flex-col">
            <span className="font-medium">{o.label}</span>
            {o.description && <span className="text-(length:--gc-text-sm) text-(--gc-muted)">{o.description}</span>}
          </span>
        </label>
      ))}
    </div>
  )
}
