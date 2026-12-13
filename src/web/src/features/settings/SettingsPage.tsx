import { ChevronDown } from 'lucide-react'
import type { ComponentType } from 'react'
import { useStrings } from '@/lib/i18n'
import strings from './strings'

/**
 * 設定頁區塊：`sections/<名>.tsx` 預設匯出元件就自動出現；`export const order = 數字` 決定順序（小的在前，預設 50）。
 * `export const group = 'demo'` 的區塊（資料來源、後端、代號）收在最下面的「展示用」收合裡，平常看不到。
 */
type SectionModule = { default: ComponentType; order?: number; group?: string }

const sections = Object.entries(import.meta.glob<SectionModule>('./sections/*.tsx', { eager: true }))
  .map(([file, mod]) => ({ file, Component: mod.default, order: mod.order ?? 50, demo: mod.group === 'demo' }))
  .sort((a, b) => a.order - b.order || a.file.localeCompare(b.file))

export default function SettingsPage() {
  const t = useStrings(strings)
  return (
    <section className="flex flex-col gap-(--gc-space-8)">
      <h1 className="font-num text-[34px] leading-none font-bold tracking-wide uppercase lg:text-[44px]">{t.title}</h1>
      {sections
        .filter((s) => !s.demo)
        .map(({ file, Component }) => (
          <Component key={file} />
        ))}
      <details data-testid="settings-demo" className="group rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-panel)">
        <summary className="flex min-h-(--gc-tap) cursor-pointer list-none items-center gap-(--gc-space-3) p-(--gc-space-4) select-none [&::-webkit-details-marker]:hidden">
          <span className="flex flex-1 flex-col">
            <span className="text-(length:--gc-text-lg) font-semibold">{t.demo}</span>
            <span className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.demoHint}</span>
          </span>
          <ChevronDown aria-hidden className="size-5 shrink-0 text-(--gc-muted) transition-transform group-open:rotate-180" />
        </summary>
        <div className="flex flex-col gap-(--gc-space-6) border-t border-(--gc-border) p-(--gc-space-4)">
          {sections
            .filter((s) => s.demo)
            .map(({ file, Component }) => (
              <Component key={file} />
            ))}
        </div>
      </details>
    </section>
  )
}
