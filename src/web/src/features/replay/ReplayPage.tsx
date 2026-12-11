import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router'
import { PATHS, toPath } from '@/app/paths'
import { useStrings } from '@/lib/i18n'
import { setSetting } from '@/lib/settings'
import { fill, loadIndex, loadReplay, reloadReplay, selectRun, shortTime, startClock, useReplayState } from './recording'
import strings from './strings'

export default function ReplayPage() {
  const t = useStrings(strings)
  const navigate = useNavigate()
  const state = useReplayState()
  const [runs, setRuns] = useState<string[]>([])

  useEffect(() => {
    void loadReplay()
    loadIndex().then((i) => setRuns(i.runs), () => setRuns([]))
  }, [])

  function start() {
    if (state.status !== 'ready') return
    setSetting('mode', 'replay')
    startClock()
    navigate(toPath(PATHS.job, { jobId: state.manifest.job_id }))
  }

  const m = state.status === 'ready' ? state.manifest : null
  const stored = m?.media.filter((x) => x.stored).length ?? 0
  return (
    <section className="flex flex-col gap-(--gc-space-4)" data-testid="replay-page" data-status={state.status}>
      <h1 className="text-(length:--gc-text-2xl) font-bold">{t.title}</h1>
      <p className="text-(--gc-muted)">{t.intro}</p>

      {runs.length > 1 && (
        <label className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm)">
          {t.run}
          <select
            data-testid="replay-run"
            value={state.run ?? ''}
            onChange={(e) => {
              selectRun(e.target.value)
              void reloadReplay()
            }}
            className="min-h-(--gc-tap) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-2)"
          >
            {runs.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </label>
      )}

      {(state.status === 'idle' || state.status === 'loading') && <p className="text-(--gc-muted)">{t.loading}</p>}

      {(state.status === 'rejected' || state.status === 'error') && (
        <div role="alert" data-testid="replay-rejected" className={ALERT}>
          <p className="font-semibold">{state.status === 'rejected' ? t.rejected : t.loadError}</p>
          <p className="break-words" data-testid="replay-reason">
            {state.reason}
          </p>
          <button type="button" onClick={() => void reloadReplay()} className="self-start font-semibold text-(--gc-accent) underline">
            {t.retry}
          </button>
        </div>
      )}

      {m && (
        <dl data-testid="replay-info" className="grid grid-cols-[auto_1fr] gap-x-(--gc-space-3) gap-y-(--gc-space-1) text-(length:--gc-text-sm)">
          <dt className="text-(--gc-muted)">{t.run}</dt>
          <dd className="break-all">{state.run}</dd>
          <dt className="text-(--gc-muted)">{t.recordedAt}</dt>
          <dd data-testid="replay-recorded-at">{shortTime(m.recorded_at)}</dd>
          <dt className="text-(--gc-muted)">{t.commit}</dt>
          <dd data-testid="replay-commit">
            <code>{m.backend_commit}</code>
          </dd>
          <dt className="text-(--gc-muted)">{t.exercise}</dt>
          <dd>{m.exercise}</dd>
          <dt className="text-(--gc-muted)">{t.media}</dt>
          <dd>{stored ? fill(t.mediaStored, { n: stored }) : t.mediaNotStored}</dd>
          {m.note && (
            <>
              <dt className="text-(--gc-muted)">{t.note}</dt>
              <dd className="break-words">{m.note}</dd>
            </>
          )}
        </dl>
      )}

      <button
        type="button"
        data-testid="replay-start"
        disabled={!m}
        onClick={start}
        className="min-h-(--gc-tap) rounded-(--gc-radius) bg-(--gc-accent) px-(--gc-space-4) font-semibold text-(--gc-accent-fg) disabled:opacity-60"
      >
        {t.start}
      </button>
    </section>
  )
}

const ALERT =
  'flex flex-col gap-(--gc-space-2) rounded-(--gc-radius) border border-(--gc-status-fix) bg-(--gc-status-fix-bg) p-(--gc-space-4) text-(length:--gc-text-sm)'
