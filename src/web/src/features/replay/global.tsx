import { useEffect } from 'react'
import { useSetting } from '@/app/user'
import BackendDown from '@/components/BackendDown'
import { useStrings } from '@/lib/i18n'
import { fill, loadReplay, shortTime, useReplayState } from './recording'
import strings from './strings'

/** 重播時每一頁都看得到：REPLAY、錄製日期、後端 commit（不會被當成現場的真結果）。 */
function ReplayBanner() {
  const t = useStrings(strings)
  const mode = useSetting('mode')
  const state = useReplayState()
  useEffect(() => {
    if (mode === 'replay') void loadReplay()
  }, [mode])
  if (mode !== 'replay') return null
  const m = state.status === 'ready' ? state.manifest : null
  return (
    <div
      role="status"
      data-testid="replay-banner"
      data-commit={m?.backend_commit ?? ''}
      data-recorded-at={m?.recorded_at ?? ''}
      className="pointer-events-none fixed inset-x-0 top-0 z-40 flex justify-center"
    >
      <p className="pointer-events-auto flex flex-wrap items-center gap-x-(--gc-space-2) rounded-b-(--gc-radius) bg-(--gc-mode-replay) px-(--gc-space-3) py-(--gc-space-1) text-(length:--gc-text-xs) font-semibold text-white shadow">
        <span className="tracking-widest">{t.banner}</span>
        {m && <span>{fill(t.bannerRecorded, { date: shortTime(m.recorded_at) })}</span>}
        {m && <code>{fill(t.bannerCommit, { commit: m.backend_commit })}</code>}
        {(state.status === 'rejected' || state.status === 'error') && (
          <span className="break-all">{fill(t.bannerRejected, { reason: state.reason })}</span>
        )}
      </p>
    </div>
  )
}

/** 全站浮層：重播標籤＋真後端連不上的提示（D8b1）。 */
export default function ReplayGlobal() {
  return (
    <>
      <ReplayBanner />
      <BackendDown />
    </>
  )
}
