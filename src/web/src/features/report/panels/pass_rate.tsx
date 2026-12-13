import { SectionTitle } from '@/components/hud/blocks'
import { passCounts, passRate } from '@/lib/coach/lines'
import { useStrings } from '@/lib/i18n'
import type { PanelDef, PanelProps } from './index'
import strings, { fill } from './top.strings'

/**
 * 檢查通過率（進階裡）：ROY-782 以前放在最上面的分數位置，現在最上面是這組分數，原本的通過率和怎麼算搬到這裡，內容不變。
 * 判得出的檢查（ok 或 fix）裡通過的比例；一條都判不出時是「—」加「看不到」。
 */
function PassRate({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const report = ctx.report!
  const rate = passRate(report)
  const counts = passCounts(report)
  return (
    <section data-testid="pass-rate" data-rate={rate === null ? '' : Math.round(rate * 100)}>
      <SectionTitle right={rate === null ? t.passRateNone : `${Math.round(rate * 100)}%`}>{t.passRate}</SectionTitle>
      {counts.judged > 0 && (
        <p data-testid="pass-rate-note" className="text-xs opacity-60">
          {fill(t.passRateNote, counts)}
        </p>
      )}
    </section>
  )
}

export default { id: 'pass_rate', order: 100, zone: 'details', when: (ctx) => ctx.report !== null, Component: PassRate } satisfies PanelDef
