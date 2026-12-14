import { useState, type ReactNode } from 'react'
import { useStrings } from '@/lib/i18n'
import strings from './hud.strings'

/** 轉播風 HUD 的小積木。顏色只用 `--gc-*` 變數（T1a 的 tokens.css 定義）；淡字、細線用 currentColor 加透明度。 */
export type Status = 'ok' | 'fix' | 'unknown' | 'wait'
export type CheckItem = { key: string; label: string; value?: string; status: Status; note?: string }
export const NUM = 'font-(family-name:--gc-font-num) font-bold leading-none tabular-nums'
const STATUS_BG: Record<Status, string> = { ok: 'bg-(--gc-ok)', fix: 'bg-(--gc-fix)', unknown: 'bg-(--gc-unknown)', wait: 'bg-(--gc-wait)' }
const VALUE_TONE: Record<Status, string> = { ok: 'text-(--gc-ok)', fix: 'text-(--gc-fix)', unknown: 'opacity-50', wait: 'opacity-50' }
const MARK = { 1: 'var(--gc-mark-1)', 2: 'var(--gc-mark-2)', 3: 'var(--gc-mark-3)' }

/** 狀態色塊（通過／要改／看不到／等待），大小由 className 給。 */
export function StatusChip({ status, className }: { status: Status; className: string }) {
  return <span data-status={status} className={`rounded-sm ${STATUS_BG[status]} ${className}`} />
}

/** 右側面板：寬螢幕固定 440 px，窄螢幕滿版（放在影片下面）。 */
export function Panel({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <aside className={`w-full shrink-0 overflow-y-auto bg-(--gc-panel)/95 px-5 pt-4 pb-24 backdrop-blur lg:w-[440px] ${className}`}>{children}</aside>
}

/** 區塊標題：下面一條 40 px 寬的強調色短線；right 放右邊（例：「現在」）。 */
export function SectionTitle({ children, right }: { children: ReactNode; right?: ReactNode }) {
  return (
    <div className="mt-4 mb-2 flex items-end justify-between border-b border-current/10 pb-1">
      <h3 className="relative text-[15px] font-semibold tracking-wide">
        {children}
        <span className="absolute -bottom-[5px] left-0 h-[3px] w-10 rounded bg-(--gc-accent)" />
      </h3>
      {right && <span className="text-sm opacity-60">{right}</span>}
    </div>
  )
}

/** 大數字卡：標籤、數字（單位用強調色）、一行註解；accent 加強調色外框。 */
export function StatCard({ label, value, unit, note, accent }: { label: string; value: ReactNode; unit?: string; note?: ReactNode; accent?: boolean }) {
  return (
    <div className={`rounded-lg border bg-(--gc-panel) p-4 ${accent ? 'border-(--gc-accent)' : 'border-current/10'}`}>
      <div className="mb-1 text-[13px] opacity-60">{label}</div>
      <span className={`${NUM} text-[44px]`}>{value}</span>
      {unit && <span className="ml-1 text-lg text-(--gc-accent)">{unit}</span>}
      {note && <div className="mt-2 text-[13px] opacity-50">{note}</div>}
    </div>
  )
}

/** 分數標頭：左邊窄體大寫標題＋一行說明，右邊 56 px 分數＋標籤（例：檢查通過率、即時分數）。 */
export function ScoreHeader({ title, sub, score, unit, label }: { title: string; sub?: string; score: ReactNode; unit?: string; label?: string }) {
  return (
    <header className="flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h1 className={`${NUM} text-[40px] tracking-wide uppercase`}>{title}</h1>
        {sub && <p className="mt-1 text-[15px] opacity-70">{sub}</p>}
      </div>
      <div className="shrink-0 text-right">
        <span className={`${NUM} text-[56px]`}>{score}</span>
        {unit && <span className="text-lg text-(--gc-accent)">{unit}</span>}
        {label && <div className="text-xs opacity-50">{label}</div>}
      </div>
    </header>
  )
}

/** 動作階段：目前那格亮起。 */
export function Phases({ names, active }: { names: readonly string[]; active?: string }) {
  const cls = (p: string) => (p === active ? 'bg-(--gc-accent) text-(--gc-page)' : 'bg-current/10')
  return (
    <div className="mt-3 grid grid-flow-col gap-1">
      {names.map((p) => <span key={p} className={`rounded py-1.5 text-center text-[15px] font-semibold ${cls(p)}`}>{p}</span>)}
    </div>
  )
}

/** 大角度（84 px）＋名稱＋階段；value 是 null＝看不到。 */
export function BigAngle({ value, label, phase }: { value: number | null; label: string; phase?: string }) {
  const t = useStrings(strings)
  return (
    <section className="mt-3 flex items-end gap-3">
      <span className={`${NUM} text-[84px]`}>{value === null ? '—' : `${Math.round(value)}°`}</span>
      <div className="pb-2 text-[15px]">
        <div className="opacity-70">{label}</div>
        <div className="font-semibold text-(--gc-accent)">{value === null ? t.unseen : phase}</div>
      </div>
    </section>
  )
}

/** 數字格：兩欄，每格「名稱＋大數字」。 */
export function NumberGrid({ items }: { items: { label: string; value: ReactNode }[] }) {
  return (
    <dl className="grid grid-cols-2 gap-x-4 gap-y-2">
      {items.map((it) => (
        <div key={it.label}>
          <dt className="text-[13px] opacity-60">{it.label}</dt>
          <dd className={`${NUM} text-[28px]`}>{it.value}</dd>
        </div>
      ))}
    </dl>
  )
}

/** 即時數值列：①②③ 和骨架上的編號同色（--gc-mark-1..3）；value 是 null＝看不到。 */
export function LiveReadout({ items }: { items: { n: 1 | 2 | 3; label: string; value: string | null }[] }) {
  const t = useStrings(strings)
  return (
    <section>
      <SectionTitle right={t.now}>{t.live}</SectionTitle>
      <ul className="flex flex-col gap-1.5">
        {items.map((m) => (
          <li key={m.n} className="flex items-center gap-2.5">
            <span className={`${NUM} grid size-6 place-items-center rounded-full text-sm text-(--gc-stage)`} style={{ background: MARK[m.n] }}>{m.n}</span>
            <span className="flex-1 text-[15px]">{m.label}</span>
            <span className={`${NUM} text-[26px] ${m.value === null ? 'opacity-50' : ''}`} style={{ color: m.value === null ? undefined : MARK[m.n] }}>{m.value ?? t.unseen}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** 檢查清單：色塊＋名稱＋量到的值；wait 顯示「等待」，unknown 沒給值時顯示「看不到」。 */
export function CheckList({ items }: { items: CheckItem[] }) {
  const t = useStrings(strings)
  const text = (c: CheckItem) => (c.status === 'wait' ? t.wait : (c.value ?? (c.status === 'unknown' ? t.unseen : '')))
  return (
    <ul className="flex flex-col gap-1.5">
      {items.map((c) => (
        <li key={c.key} data-status={c.status} className="flex flex-wrap items-center gap-x-2.5 text-[15px]">
          <StatusChip status={c.status} className="size-3 shrink-0" />
          <span className={`flex-1 ${c.status === 'wait' ? 'opacity-50' : ''}`}>{c.label}</span>
          <span className={`${NUM} w-20 text-right text-lg ${VALUE_TONE[c.status]}`}>{text(c)}</span>
          {c.note && <span className="basis-full pl-[22px] text-xs opacity-50">{c.note}</span>}
        </li>
      ))}
    </ul>
  )
}

/**
 * 細節收合：平常收起來；title 沒給就是「細節」。defaultOpen：一進來就打開（即時頁，ROY-796）。
 * 打開、收起來記在元件裡（使用者收起來之後重畫也不會自己又打開）；換頁、重新整理回到 defaultOpen。
 */
export function Details({ title, children, defaultOpen = false, testId }: { title?: string; children: ReactNode; defaultOpen?: boolean; testId?: string }) {
  const t = useStrings(strings)
  const [open, setOpen] = useState(defaultOpen)
  return (
    <details className="mt-4" open={open} onToggle={(e) => setOpen(e.currentTarget.open)} data-testid={testId}>
      <summary className="cursor-pointer border-b border-current/10 pb-1 text-[15px] font-semibold opacity-80 select-none">{title ?? t.details}</summary>
      {children}
    </details>
  )
}
