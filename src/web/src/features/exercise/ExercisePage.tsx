import { Camera, CircleAlert, ExternalLink, PersonStanding, Upload, Users } from 'lucide-react'
import { useState } from 'react'
import { Link, Navigate, useParams } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import type { Standards } from '@contracts/standards'
import { PATHS, toPath } from '@/app/paths'
import { PreviewSlot } from '@/components/PreviewSlot'
import { Button } from '@/components/ui/button'
import { useGet } from '@/lib/api/useGet'
import { HTML_LANG, useLang, useStrings } from '@/lib/i18n'
import strings from './strings'

type Exercise = z.output<typeof Catalog>['exercises'][number]
type T = Record<keyof (typeof strings)['en'], string>

const h2 = 'text-(length:--gc-text-lg) font-semibold'
const box = 'flex flex-col gap-(--gc-space-3) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4)'
/** 出處只顯示網域；合約的網址樣式比 URL 寬，解析不了就照原樣顯示，不讓整頁壞掉。 */
function hostOf(url: string): string {
  try {
    return new URL(url).hostname
  } catch {
    return url
  }
}

/** 目錄裡的視角、部位 → 介面字；合約多了新值就照原樣顯示。 */
const word = (t: T, key: string) => (t as Record<string, string>)[key] ?? key.replace(/^[a-z]+_/, '')

/** 動作說明頁：要領、常見錯誤、3D 示範位、手機怎麼擺，全部來自目錄與標準；沒開放的動作擋回首頁。 */
export default function ExercisePage() {
  const t = useStrings(strings)
  const { exerciseId = '' } = useParams()
  const { data, error, reload } = useGet<z.output<typeof Catalog>>('/api/exercises')
  if (error)
    return (
      <div role="alert" className="flex flex-col items-start gap-(--gc-space-2) text-(--gc-status-fix)">
        {t.loadFailed.replace('{msg}', error.message)}
        <Button variant="outline" onClick={reload}>{t.retry}</Button>
      </div>
    )
  if (!data) return <p className="text-(--gc-muted)">{t.loading}</p>
  const ex = data.exercises.find((e) => e.id === exerciseId)
  if (!ex || ex.status !== 'available') return <Navigate to={PATHS.home} replace />
  return <Available ex={ex} t={t} />
}

function Available({ ex, t }: { ex: Exercise; t: T }) {
  const lang = useLang()
  const standards = useGet<z.output<typeof Standards>>('/api/exercises/{exercise}/standards', { exercise: ex.id })
  const rules = new Map(standards.data?.rules.map((r) => [r.rule_id, r]))
  const [ruleId, setRuleId] = useState<string | null>(null)
  const list = (items: readonly string[], prefix: string, type: Intl.ListFormatType) =>
    new Intl.ListFormat(HTML_LANG[lang], { type }).format(items.map((v) => word(t, `${prefix}_${v}`)))
  const views = (items: readonly string[]) => list(items, 'view', 'disjunction')
  const query = `?exercise=${encodeURIComponent(ex.id)}`

  return (
    <article className="flex flex-col gap-(--gc-space-6)">
      <header className="flex flex-col gap-(--gc-space-1)">
        <h1 className="text-(length:--gc-text-2xl) font-bold leading-tight">{ex.name[lang]}</h1>
        <p className="text-(--gc-muted)">{t.steps}</p>
      </header>

      <PreviewSlot exerciseId={ex.id} mode={ruleId ? 'error' : 'demo'} ruleId={ruleId ?? undefined} size="lg" />

      <section aria-labelledby="ex-cues" className={box}>
        <h2 id="ex-cues" className={h2}>{t.cues}</h2>
        <ol data-testid="cues" className="flex list-decimal flex-col gap-(--gc-space-2) pl-(--gc-space-6)">
          {ex.cues.map((c, i) => (
            <li key={i}>{c[lang]}</li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="ex-errors" className={box}>
        <h2 id="ex-errors" className={h2}>{t.errors}</h2>
        <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.errorsHint}</p>
        {standards.error && (
          <div role="alert" data-testid="standards-error" className="flex flex-wrap items-center gap-(--gc-space-2) text-(length:--gc-text-sm) text-(--gc-status-fix)">
            {t.standardsFailed.replace('{msg}', standards.error.message)}
            <Button variant="outline" size="sm" onClick={standards.reload}>{t.retry}</Button>
          </div>
        )}
        <ul data-testid="common-errors" className="flex flex-col gap-(--gc-space-2)">
          {ex.common_errors.map((e) => {
            const rule = rules.get(e.rule_id)
            return (
              <li key={e.rule_id} data-rule-id={e.rule_id} className="flex flex-col gap-(--gc-space-1)">
                <button
                  type="button"
                  aria-pressed={ruleId === e.rule_id}
                  onClick={() => setRuleId(ruleId === e.rule_id ? null : e.rule_id)}
                  className="flex min-h-(--gc-tap) items-center gap-(--gc-space-2) rounded-(--gc-radius) px-(--gc-space-2) text-left aria-pressed:bg-(--gc-status-fix-bg)"
                >
                  <CircleAlert aria-hidden className="size-4 shrink-0 text-(--gc-status-fix)" />
                  {e.label[lang]}
                </button>
                {rule && (
                  <p className="flex flex-wrap gap-x-(--gc-space-3) pl-(--gc-space-8) text-(length:--gc-text-xs) text-(--gc-muted)">
                    <span>{t.seenFrom.replace('{views}', views(rule.applicable_views))}</span>
                    <a href={rule.source.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 underline">
                      {t.source}: {hostOf(rule.source.url)}
                      <ExternalLink aria-hidden className="size-3" />
                    </a>
                  </p>
                )}
              </li>
            )
          })}
        </ul>
        {ruleId && (
          <Button variant="outline" className="self-start" onClick={() => setRuleId(null)}>{t.showDemo}</Button>
        )}
      </section>

      {ex.camera && (
        <section aria-labelledby="ex-camera" className={box}>
          <h2 id="ex-camera" className={h2}>{t.camera}</h2>
          <ul className="flex flex-col gap-(--gc-space-2)">
            <li className="flex gap-(--gc-space-2)">
              <Users aria-hidden className="mt-0.5 size-4 shrink-0" />
              {t.alone}
            </li>
            <li data-testid="camera-views" className="flex gap-(--gc-space-2)">
              <Camera aria-hidden className="mt-0.5 size-4 shrink-0" />
              {t.views.replace('{views}', views(ex.camera.views))}
            </li>
            <li data-testid="camera-parts" className="flex gap-(--gc-space-2)">
              <PersonStanding aria-hidden className="mt-0.5 size-4 shrink-0" />
              {t.parts.replace('{parts}', list(ex.camera.must_include, 'part', 'conjunction'))}
            </li>
          </ul>
          <p data-testid="camera-tips" className="rounded-(--gc-radius) bg-(--gc-bg) p-(--gc-space-3) text-(length:--gc-text-sm)">
            {ex.camera.tips[lang]}
          </p>
        </section>
      )}

      <section className="flex flex-col gap-(--gc-space-3)">
        <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.chosen.replace('{name}', ex.name[lang])}</p>
        <div className="grid grid-cols-2 gap-(--gc-space-2)">
          <Button asChild variant="outline" size="lg" className="min-h-(--gc-tap)">
            <Link to={toPath(PATHS.upload, { exerciseId: ex.id })}>
              <Upload aria-hidden />
              {t.upload}
            </Link>
          </Button>
          <Button asChild size="lg" className="min-h-(--gc-tap)">
            <Link to={PATHS.capture + query}>
              <Camera aria-hidden />
              {t.record}
            </Link>
          </Button>
        </div>
      </section>
    </article>
  )
}
