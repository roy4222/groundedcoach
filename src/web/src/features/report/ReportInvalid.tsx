import { useState } from 'react'
import { Copy } from 'lucide-react'
import { useStrings } from '@/lib/i18n'
import strings from './panels/coach.strings'
import type { PanelCtx } from './panels'

/** 給開發者的錯誤資訊：session 與工作代號、合約不合的地方。只放進剪貼簿，畫面上不直接顯示。 */
const problemText = (ctx: PanelCtx) =>
  [
    `session_id: ${ctx.sessionId}`,
    `job_id: ${ctx.reportProblem?.jobId ?? '—'}`,
    `report: ${ctx.reportState}`,
    ctx.reportProblem?.message ?? '',
  ].join('\n')

/**
 * 報告格式有誤：不繞過合約驗證、不顯示報告內容；影片和每一下照常。按鈕把錯誤資訊複製給開發者。
 * ROY-782：從 AI 教練面板搬到最上面的分數那一塊（AI 教練收進「進階」，這個提醒不能跟著藏起來）。
 */
export function ReportInvalid({ ctx }: { ctx: PanelCtx }) {
  const t = useStrings(strings)
  const [copy, setCopy] = useState<'idle' | 'copied' | 'failed'>('idle')
  const text = problemText(ctx)
  const onCopy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setCopy('copied')
    } catch {
      setCopy('failed')
    }
  }
  return (
    <div role="alert" data-testid="report-invalid" className="mt-2 flex flex-col gap-2 rounded-md border border-(--gc-fix)/60 bg-(--gc-fix)/10 p-3">
      <p className="text-[15px] font-semibold text-(--gc-fix)">{t.invalidTitle}</p>
      <p className="text-[13px] opacity-70">{t.invalidNote}</p>
      <button
        type="button"
        data-testid="copy-problem"
        onClick={() => void onCopy()}
        className="inline-flex min-h-(--gc-tap) items-center gap-2 self-start rounded-md border border-current/20 px-3 text-sm font-semibold hover:border-(--gc-accent)"
      >
        <Copy aria-hidden className="size-4" />
        {copy === 'copied' ? t.copied : t.copy}
      </button>
      {copy === 'failed' && (
        <>
          <p className="text-xs opacity-70">{t.copyFailed}</p>
          <textarea readOnly value={text} rows={4} className="w-full rounded border border-current/20 bg-transparent p-2 font-mono text-xs" />
        </>
      )}
    </div>
  )
}
