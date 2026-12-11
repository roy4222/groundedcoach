import { ChevronRight, Clock } from 'lucide-react'
import { Link } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import { PATHS, toPath } from '@/app/paths'
import { Status } from '@/app/Status'
import shell from '@/app/strings'
import { Button } from '@/components/ui/button'
import { useGet } from '@/lib/api/useGet'
import { useLang, useStrings } from '@/lib/i18n'
import strings from './strings'

type Exercise = z.output<typeof Catalog>['exercises'][number]

const card = 'flex min-h-(--gc-tap) items-center gap-(--gc-space-3) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4)'
const h2 = 'text-(length:--gc-text-lg) font-semibold'

/** 首頁：動作清單全來自 GET /api/exercises（可用的能點，即將推出的分開列、不能點）。 */
export default function HomePage() {
  const t = useStrings(strings)
  const s = useStrings(shell)
  const lang = useLang()
  const { data, error, reload } = useGet<z.output<typeof Catalog>>('/api/exercises')
  const by = (ok: boolean) => (data?.exercises ?? []).filter((e) => (e.status === 'available') === ok)
  const [available, soon] = [by(true), by(false)]
  const summary = (e: Exercise) =>
    t.summary.replace('{cues}', String(e.cues.length)).replace('{errors}', String(e.common_errors.length))

  return (
    <section className="flex flex-col gap-(--gc-space-6)">
      <header className="flex flex-col gap-(--gc-space-2)">
        <h1 className="text-(length:--gc-text-2xl) font-bold leading-tight">{s.homeTitle}</h1>
        <p className="text-(--gc-muted)">{s.homeIntro}</p>
      </header>

      <section aria-labelledby="home-available" className="flex flex-col gap-(--gc-space-3)">
        <h2 id="home-available" className={h2}>{t.pick}</h2>
        <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.pickHint}</p>
        {error ? (
          <div role="alert" className="flex flex-col items-start gap-(--gc-space-2) text-(--gc-status-fix)">
            {t.loadFailed.replace('{msg}', error.message)}
            <Button variant="outline" onClick={reload}>{t.retry}</Button>
          </div>
        ) : !data ? (
          <p className="text-(--gc-muted)">{t.loading}</p>
        ) : (
          <>
            <ul data-testid="exercises-available" aria-label={t.available} className="flex flex-col gap-(--gc-space-2)">
              {available.map((e) => (
                <li key={e.id}>
                  <Link to={toPath(PATHS.exercise, { exerciseId: e.id })} data-exercise={e.id} className={`${card} hover:border-(--gc-accent)`}>
                    <span className="flex flex-1 flex-col">
                      <span className="font-semibold">{e.name[lang]}</span>
                      <span className="text-(length:--gc-text-sm) text-(--gc-muted)">{summary(e)}</span>
                    </span>
                    <ChevronRight aria-hidden className="size-5 text-(--gc-muted)" />
                  </Link>
                </li>
              ))}
            </ul>
            {available.length === 0 && <p className="text-(--gc-muted)">{t.noneAvailable}</p>}
          </>
        )}
      </section>

      {soon.length > 0 && (
        <section aria-labelledby="home-soon" className="flex flex-col gap-(--gc-space-3)">
          <h2 id="home-soon" className={h2}>{t.comingSoon}</h2>
          <ul data-testid="exercises-coming-soon" className="grid grid-cols-1 gap-(--gc-space-2) sm:grid-cols-2">
            {soon.map((e) => (
              <li key={e.id} data-exercise={e.id} aria-disabled className={`${card} border-dashed text-(--gc-muted)`}>
                <span className="flex-1">{e.name[lang]}</span>
                <span className="inline-flex items-center gap-(--gc-space-1) text-(length:--gc-text-xs)">
                  <Clock aria-hidden className="size-3.5" />
                  {t.soonBadge}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4)">
        <h2 className="mb-(--gc-space-2) text-(length:--gc-text-sm) font-semibold">{s.legendTitle}</h2>
        <div className="flex flex-wrap gap-(--gc-space-2)">
          <Status kind="ok" />
          <Status kind="fix" />
          <Status kind="unknown" />
        </div>
      </section>
    </section>
  )
}
