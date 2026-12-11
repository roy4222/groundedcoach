import type { ComponentType } from 'react'
import { useStrings } from '@/lib/i18n'
import strings from './strings'

/**
 * 設定頁區塊：`sections/<名>.tsx` 預設匯出元件就自動出現；`export const order = 數字` 決定順序（小的在前，預設 50）。
 * 之後的票（例：D8b1 後端網址與連線測試）只新增區塊檔。
 */
type SectionModule = { default: ComponentType; order?: number }

const sections = Object.entries(import.meta.glob<SectionModule>('./sections/*.tsx', { eager: true }))
  .map(([file, mod]) => ({ file, Component: mod.default, order: mod.order ?? 50 }))
  .sort((a, b) => a.order - b.order || a.file.localeCompare(b.file))

export default function SettingsPage() {
  const t = useStrings(strings)
  return (
    <section className="flex flex-col gap-(--gc-space-6)">
      <h1 className="text-(length:--gc-text-2xl) font-bold">{t.title}</h1>
      {sections.map(({ file, Component }) => (
        <Component key={file} />
      ))}
    </section>
  )
}
