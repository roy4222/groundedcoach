/** PROTOTYPE：讀報告（照合約驗；沒過就退回原始 JSON 並標出來）＋把報告整理成「AI 教練」那一欄的句子。 */
import { useEffect, useState } from 'react'
import type { Report } from '@/features/report/useAnalysisData'
import { api } from '@/lib/api/client'
import { currentSource } from '@/lib/api/source'
import { RULE_ZH, VERIFIER_ZH } from './api'
import type { AdviceItem } from './hud'

export type ReportLoad = { report: Report | null; broken: boolean; loading: boolean }

export async function loadReport(sessionId: string): Promise<{ report: Report | null; broken: boolean }> {
  try {
    return { report: await api.get<Report>('/api/sessions/{session_id}/report', { params: { session_id: sessionId } }), broken: false }
  } catch {
    const src = currentSource()
    const r = await fetch(`${src.base()}/api/sessions/${encodeURIComponent(sessionId)}/report`, { headers: src.headers() })
    return r.ok ? { report: (await r.json()) as Report, broken: true } : { report: null, broken: false }
  }
}

export function useReport(sessionId: string | null): ReportLoad {
  const [st, setSt] = useState<ReportLoad & { id: string | null }>({ id: null, report: null, broken: false, loading: false })
  useEffect(() => {
    if (!sessionId) return
    let alive = true
    void loadReport(sessionId).then((r) => alive && setSt({ id: sessionId, ...r, loading: false }))
    return () => {
      alive = false
    }
  }, [sessionId])
  if (!sessionId) return { report: null, broken: false, loading: false }
  if (st.id !== sessionId) return { report: null, broken: false, loading: true }
  return st
}

const num = (v: number | null | undefined, d = 2) => (v == null ? '—' : v.toFixed(d))

/** 要改的放最前面，接著這組概況、做得好、下一組 */
export function reportAdvice(report: Report | null): AdviceItem[] {
  if (!report) return []
  const claims = new Map(report.claims.map((c) => [c.id, c]))
  const item = (id: string | null | undefined, tone: AdviceItem['tone'], tag: string): AdviceItem | null => {
    const c = id ? claims.get(id) : undefined
    if (!c) return null
    const r = c.basis.rule
    const basis = r
      ? `規則 ${num(r.value)} ${r.op} ${r.threshold}${r.value_status === 'proposed' ? '（暫定門檻）' : ''}`
      : c.basis.model
        ? `決策模型選「${c.basis.model.choice}」`
        : undefined
    return { key: c.id, tone: c.verifier.status === 'undecidable' ? 'blocked' : tone, tag, text: c.text, basis, verified: VERIFIER_ZH[c.verifier.status] }
  }
  const s = report.sections
  // 新手模式藏起來的低嚴重度項目，改成「小提醒」顯示（不然系統抓到了，使用者卻看不到）
  const label = (rule: string) => RULE_ZH[rule] ?? report.reps.flatMap((r) => r.checks).find((c) => c.rule_id === rule)?.label ?? rule
  const minor: AdviceItem[] = report.omitted.map((o) => ({
    key: `o-${o.rule_id}`,
    tone: 'fix',
    tag: '小提醒',
    text: `${label(o.rule_id)}：${o.check_ids.length} 下都有`,
    basis: o.reason === 'below_min_severity' ? '新手模式不列為「要改」，只提醒' : '名額滿了沒列進「要改」',
  }))
  return [
    ...s.to_fix.map((id) => item(id, 'fix', '要改')),
    ...minor,
    item(s.overview.sentence_id, 'info', '這組'),
    item(s.did_well, 'ok', '做得好'),
    item(s.next_set.sentence_id, 'info', `下一組${s.next_set.rest_sec != null ? ` · 休息 ${s.next_set.rest_sec} 秒` : ''}`),
  ].filter((x): x is AdviceItem => !!x)
}
