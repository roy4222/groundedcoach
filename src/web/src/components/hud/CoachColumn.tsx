import type { ReactNode } from 'react'
import { useStrings } from '@/lib/i18n'
import { SectionTitle } from './blocks'
import strings from './hud.strings'

/** 一句建議。tag 是段名（要改、小提醒…，呼叫端給）；verdict 沒給＝沒經過查核。 */
export type CoachLine = { key: string; tone: 'fix' | 'ok' | 'info'; tag: string; text: string; basis?: string; verdict?: 'verified' | 'rewritten' | 'blocked' }

/** [左邊線, 段名底色]；被攔下的一律用「看不到」的灰。 */
const TONE = {
  fix: ['border-(--gc-fix)', 'bg-(--gc-fix)'],
  ok: ['border-(--gc-ok)', 'bg-(--gc-ok)'],
  info: ['border-(--gc-accent)', 'bg-(--gc-accent)'],
  blocked: ['border-(--gc-unknown)', 'bg-(--gc-unknown)'],
}

/** AI 教練欄：照給的順序列句子，第一句放大；被查核攔下的劃掉、改灰；每句下面一行依據。 */
export function CoachColumn({ lines, right }: { lines: CoachLine[]; right?: ReactNode }) {
  const t = useStrings(strings)
  return (
    <section>
      <SectionTitle right={right}>{t.coach}</SectionTitle>
      {!lines.length && <p className="text-sm opacity-50">{t.coachEmpty}</p>}
      <ol className="flex flex-col gap-2">
        {lines.map((l, i) => {
          const [line, chip] = TONE[l.verdict === 'blocked' ? 'blocked' : l.tone]
          return (
            <li key={l.key} data-verdict={l.verdict ?? 'none'} className={`border-l-4 pl-3 ${line} ${i === 0 ? 'rounded-md bg-(--gc-stage)/25 py-2' : ''}`}>
              <div className="mb-0.5 flex flex-wrap items-center gap-2 text-xs">
                <span className={`rounded px-1.5 py-0.5 font-semibold text-(--gc-stage) ${chip}`}>{l.tag}</span>
                {l.verdict && <span className={l.verdict === 'blocked' ? 'opacity-60' : 'text-(--gc-accent)'}>{t[`verdict_${l.verdict}`]}</span>}
              </div>
              {l.verdict === 'blocked' ? (
                <del className={`block opacity-50 ${i === 0 ? 'text-[17px]' : 'text-sm'}`}>{l.text}</del>
              ) : (
                <p className={i === 0 ? 'text-[17px] leading-snug' : 'text-sm leading-snug opacity-85'}>{l.text}</p>
              )}
              {l.basis && <p className="mt-0.5 truncate text-xs opacity-50">{l.basis}</p>}
            </li>
          )
        })}
      </ol>
    </section>
  )
}
