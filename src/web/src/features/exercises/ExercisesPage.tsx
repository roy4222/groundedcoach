import { Camera, Clock, Radio, Upload } from 'lucide-react'
import { useEffect, useSyncExternalStore } from 'react'
import { Link, useLocation } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import { PATHS, toPath } from '@/app/paths'
import { Figure } from '@/components/figure/Figure'
import { Details, NUM } from '@/components/hud/blocks'
import { useGet } from '@/lib/api/useGet'
import { labelOf } from '@/lib/coach/zh'
import { useLang, useStrings, type Lang } from '@/lib/i18n'
import strings from './strings'

type Exercise = z.output<typeof Catalog>['exercises'][number]
type T = Record<keyof (typeof strings)['en'], string>

/** 寬螢幕跳出外殼 40rem 的內容寬度（最寬 72rem）。用 margin 不用 transform：小人放大是 position: fixed，被 transform 包住就放不大。 */
const WIDE =
  '[--gc-wide:min(calc(100vw-2rem),72rem)] lg:[--gc-wide:min(calc(100vw-var(--gc-rail-w)-2rem),72rem)] w-(--gc-wide) mx-[calc((100%-var(--gc-wide))/2)]'
const SM = '(min-width: 640px)'
const card = 'flex h-full gap-(--gc-space-4) rounded-[calc(var(--gc-radius)+0.25rem)] border bg-(--gc-panel) p-(--gc-space-4)'
const pill = 'inline-flex min-h-(--gc-tap) items-center gap-1.5 rounded-full px-(--gc-space-4) text-(length:--gc-text-sm) font-semibold'

function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (cb) => {
      const m = window.matchMedia(query)
      m.addEventListener('change', cb)
      return () => m.removeEventListener('change', cb)
    },
    () => window.matchMedia(query).matches,
  )
}

/** 目錄的名稱就是代號（後端沒寫 catalog.json 的動作）時，換成字串檔的名稱；中文介面不露代號。 */
function nameOf(e: Exercise, lang: Lang, t: T): string {
  if (e.name[lang] !== e.id) return e.name[lang]
  return (t as Record<string, string | undefined>)[`ex_${e.id}`] ?? e.id.replaceAll('_', ' ')
}

/** 錯誤短名：中文照 lib/coach/zh.ts 的對照表（沒有的用目錄的整句）；英文用代號換空格（目錄的英文是整句，放 title）。 */
function ruleShort(id: string, lang: Lang, full: string): string {
  const code = id.replaceAll('_', ' ')
  return lang === 'zh' ? labelOf('rule', id, lang, full) : code.charAt(0).toUpperCase() + code.slice(1)
}

/** 網址的 `#動作代號`；解碼失敗（亂打的 %）當作沒有。 */
function anchor(hash: string): string {
  try {
    return decodeURIComponent(hash.slice(1))
  } catch {
    return ''
  }
}

/**
 * 動作庫：目錄（GET /api/exercises）的可用動作每個一張卡（會動的小人、拍攝角度、常見錯誤、「即時」「上傳」），
 * 即將推出的另列一張沒有按鈕的卡。舊的動作說明頁 `/exercise/:id` 轉到這裡的 `#id`，捲到那張卡。
 * 一頁最多 6 個小人（Spec）：只有可用的動作有小人，目錄 5 個可用＝5 個。
 */
export default function ExercisesPage() {
  const t = useStrings(strings)
  const lang = useLang()
  const big = useMedia(SM)
  const { hash } = useLocation()
  const target = anchor(hash)
  const { data, error, reload } = useGet<z.output<typeof Catalog>>('/api/exercises')
  const ready = data !== null

  // 網址帶 #動作：清單畫好後捲到那張卡（React Router 換頁不會自己捲到錨點）
  useEffect(() => {
    if (ready && target) document.getElementById(target)?.scrollIntoView({ block: 'start' })
  }, [ready, target])

  const available = data?.exercises.filter((e) => e.status === 'available') ?? []
  const soon = data?.exercises.filter((e) => e.status !== 'available') ?? []
  const views = (e: Exercise) => e.camera?.views.map((v) => t[`view_${v}`]).join(t.viewSep)

  return (
    <section className={`flex flex-col gap-(--gc-space-6) ${WIDE}`}>
      <header className="flex flex-col gap-(--gc-space-2)">
        <h1 className={`${NUM} text-[36px] tracking-wide uppercase lg:text-[44px]`}>{t.title}</h1>
        {data && <p className="text-[15px] text-(--gc-muted)">{t.sub.replace('{n}', String(available.length))}</p>}
      </header>

      {error ? (
        <div role="alert" className="flex flex-col items-start gap-(--gc-space-2) text-(--gc-status-fix)">
          {t.loadFailed.replace('{msg}', error.message)}
          <button type="button" onClick={reload} className={`${pill} border border-current/30 text-(--gc-fg)`}>
            {t.retry}
          </button>
        </div>
      ) : !data ? (
        <p className="text-(--gc-muted)">{t.loading}</p>
      ) : data.exercises.length === 0 ? (
        <p className="text-(--gc-muted)">{t.none}</p>
      ) : (
        <ul data-testid="exercise-library" className="grid gap-(--gc-space-4) lg:grid-cols-2">
          {available.map((e) => (
            <li key={e.id} id={e.id} className="scroll-mt-24">
              <article
                data-exercise={e.id}
                data-selected={target === e.id}
                aria-labelledby={`ex-${e.id}`}
                className={`${card} ${target === e.id ? 'border-(--gc-accent) ring-1 ring-(--gc-accent)' : 'border-current/10'}`}
              >
                {/* 動作檔照目錄的 motion_id；還沒填（null）就用動作代號找同名的動作檔 */}
                <Figure exerciseId={e.motion_id ?? e.id} size={big ? 170 : 116} className="self-start" />
                <div className="flex min-w-0 flex-1 flex-col gap-(--gc-space-2)">
                  <h2 id={`ex-${e.id}`} className="text-(length:--gc-text-xl) leading-tight font-bold">
                    {nameOf(e, lang, t)}
                  </h2>
                  {e.camera && (
                    <p data-testid="exercise-views" className="inline-flex items-center gap-(--gc-space-1) text-(length:--gc-text-sm) text-(--gc-accent)">
                      <Camera aria-hidden className="size-4 shrink-0" />
                      <span className="sr-only">{t.viewsLabel}</span>
                      {views(e)}
                    </p>
                  )}
                  {e.common_errors.length > 0 && (
                    <div>
                      <h3 className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.errors}</h3>
                      <ul data-testid="exercise-errors" className="mt-1 flex flex-wrap gap-1.5">
                        {e.common_errors.map((c) => (
                          <li
                            key={c.rule_id}
                            data-rule={c.rule_id}
                            title={c.label[lang]}
                            className="rounded bg-(--gc-status-fix-bg) px-2 py-0.5 text-(length:--gc-text-xs) text-(--gc-fix)"
                          >
                            {ruleShort(c.rule_id, lang, c.label[lang])}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  <div className="mt-auto flex flex-wrap gap-(--gc-space-2) pt-(--gc-space-1)">
                    <Link
                      to={toPath(PATHS.live, { exerciseId: e.id })}
                      aria-describedby={`ex-${e.id}`}
                      className={`${pill} bg-(--gc-accent) text-(--gc-accent-fg)`}
                    >
                      <Radio aria-hidden className="size-4" />
                      {t.live}
                    </Link>
                    <Link
                      to={toPath(PATHS.upload, { exerciseId: e.id })}
                      aria-describedby={`ex-${e.id}`}
                      className={`${pill} border border-current/25 hover:border-(--gc-accent)`}
                    >
                      <Upload aria-hidden className="size-4" />
                      {t.upload}
                    </Link>
                  </div>
                  {(e.cues.length > 0 || e.camera) && (
                    <Details title={t.more}>
                      <ol data-testid="exercise-cues" className="mt-2 flex list-decimal flex-col gap-1 pl-5 text-(length:--gc-text-sm)">
                        {e.cues.map((c, i) => (
                          <li key={i}>{c[lang]}</li>
                        ))}
                      </ol>
                      {e.camera && <p className="mt-2 text-(length:--gc-text-sm) text-(--gc-muted)">{e.camera.tips[lang]}</p>}
                    </Details>
                  )}
                </div>
              </article>
            </li>
          ))}
          {soon.map((e) => (
            <li key={e.id} id={e.id} className="scroll-mt-24">
              <article
                data-exercise={e.id}
                data-coming-soon
                data-selected={target === e.id}
                aria-labelledby={`ex-${e.id}`}
                className={`${card} border-dashed ${target === e.id ? 'border-(--gc-accent)' : 'border-current/20'} text-(--gc-muted)`}
              >
                <span
                  aria-hidden
                  style={{ width: (big ? 170 : 116) + 12, height: (big ? 170 : 116) + 12 }}
                  className="grid shrink-0 place-items-center rounded-[calc(var(--gc-radius)+0.375rem)] border border-dashed border-current/20"
                >
                  <Clock className="size-8 opacity-60" />
                </span>
                <div className="flex min-w-0 flex-1 flex-col gap-(--gc-space-2)">
                  <h2 id={`ex-${e.id}`} className="text-(length:--gc-text-xl) leading-tight font-bold text-(--gc-fg)">
                    {nameOf(e, lang, t)}
                  </h2>
                  <span className="inline-flex w-fit items-center gap-1 rounded-full border border-current/25 px-2 py-0.5 text-(length:--gc-text-xs)">
                    <Clock aria-hidden className="size-3.5" />
                    {t.soon}
                  </span>
                  <p className="text-(length:--gc-text-sm)">{t.soonBody}</p>
                </div>
              </article>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
