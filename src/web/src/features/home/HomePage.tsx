import { ChevronRight, FileMinus, Radio, Upload } from 'lucide-react'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { Link } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import type { History } from '@contracts/history'
import { PATHS, toPath } from '@/app/paths'
import { Status } from '@/app/Status'
import shell from '@/app/strings'
import { useSetting } from '@/app/user'
import { CoachG } from '@/components/coach/CoachG'
import { Figure } from '@/components/figure/Figure'
import { NUM, SectionTitle, StatCard } from '@/components/hud/blocks'
import { ApiError, ContractError } from '@/lib/api/errors'
import { useGet } from '@/lib/api/useGet'
import { labelOf } from '@/lib/coach/zh'
import { HTML_LANG, useLang, useStrings, type Lang } from '@/lib/i18n'
import strings from './strings'

type Exercise = z.output<typeof Catalog>['exercises'][number]
type Session = z.output<typeof History>['sessions'][number]
type T = Record<keyof (typeof strings)['en'], string>

/** 寬螢幕跳出外殼 40rem 的內容寬度（最寬 72rem）。用 margin 不用 transform：小人放大是 position: fixed，被 transform 包住就放不大。 */
const WIDE =
  '[--gc-wide:min(calc(100vw-2rem),72rem)] lg:[--gc-wide:min(calc(100vw-var(--gc-rail-w)-2rem),72rem)] w-(--gc-wide) mx-[calc((100%-var(--gc-wide))/2)]'
/** 小人輪流示範的間隔 */
const ROTATE_MS = 6000
const RECENT = 4
const big = 'inline-flex min-h-12 items-center justify-center gap-2 rounded-full px-(--gc-space-6) font-semibold'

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

/** 目錄的名稱；目錄沒有、或名稱就是代號時用字串檔的 `ex_<id>`（中文介面不露代號）。 */
function exerciseName(id: string, lang: Lang, catalog: Exercise[], t: T): string {
  const e = catalog.find((x) => x.id === id)
  if (e && e.name[lang] !== id) return e.name[lang]
  return (t as Record<string, string | undefined>)[`ex_${id}`] ?? id.replaceAll('_', ' ')
}

/** 錯誤短名：中文照 lib/coach/zh.ts 的對照表（沒有的用目錄的整句）；英文用代號換空格（目錄的英文是整句，太長）。 */
function ruleName(id: string, lang: Lang, catalog: Exercise[]): string {
  const code = id.replaceAll('_', ' ')
  if (lang === 'en') return code.charAt(0).toUpperCase() + code.slice(1)
  const full = catalog.flatMap((e) => e.common_errors).find((c) => c.rule_id === id)?.label.zh
  return labelOf('rule', id, lang, full ?? code)
}

/** 錯誤只顯示代碼，不顯示網址（live 模式的後端入口不上畫面）。 */
function describe(e: Error): string {
  if (e instanceof ContractError) return `${e.name}: ${e.schema}`
  if (e instanceof ApiError) return e.code
  return e.name
}

/** 最常要改：每組的 top_errors 各算一次，出現在最多組的那條；同票取比較近的。 */
function topError(sets: Session[]): [string, number] | null {
  const counts = new Map<string, number>()
  for (const s of sets) for (const id of new Set(s.top_errors)) counts.set(id, (counts.get(id) ?? 0) + 1)
  let best: [string, number] | null = null
  for (const entry of counts) if (!best || entry[1] > best[1]) best = entry
  return best
}

/** 大小人輪流示範目錄裡可用的動作（每 6 秒換一個；點下面的短條就停在那個）＋兩顆開始的大按鈕。 */
function Hero({ catalog, t, lang }: { catalog: Exercise[] | null; t: T; lang: Lang }) {
  const wide = useMedia('(min-width: 640px)')
  const demos = (catalog ?? []).filter((e) => e.status === 'available')
  const [index, setIndex] = useState(0)
  const [auto, setAuto] = useState(true)
  useEffect(() => {
    if (!auto || demos.length < 2 || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const id = setInterval(() => setIndex((i) => i + 1), ROTATE_MS)
    return () => clearInterval(id)
  }, [auto, demos.length])
  const at = demos.length ? index % demos.length : 0
  const ex = demos[at]
  const size = wide ? 220 : 136

  return (
    <section
      data-testid="hero"
      aria-label={t.demo}
      className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-(--gc-space-4) rounded-2xl border border-(--gc-border) bg-linear-to-br from-(--gc-panel) to-(--gc-page) p-(--gc-space-4) sm:gap-x-(--gc-space-8) sm:p-(--gc-space-6)"
    >
      <div className="sm:row-span-2">
        {ex ? (
          // 不換 key：同一個畫布換動作（3D 元件自己重建引擎），不會每 6 秒多開一個 WebGL
          <Figure exerciseId={ex.motion_id ?? ex.id} size={size} />
        ) : (
          <div style={{ width: size + 12, height: size + 12 }} className="rounded-[calc(var(--gc-radius)+0.375rem)] bg-(--gc-panel)" />
        )}
      </div>
      <div className="flex min-w-0 flex-col gap-(--gc-space-2) self-end sm:self-auto">
        <span className="text-(length:--gc-text-xs) font-semibold tracking-widest text-(--gc-accent) uppercase">{t.demo}</span>
        <span data-testid="hero-exercise" data-exercise={ex?.id} className="text-(length:--gc-text-xl) leading-tight font-bold sm:text-[32px]">
          {ex ? exerciseName(ex.id, lang, demos, t) : catalog ? t.demoNone : '…'}
        </span>
        {demos.length > 1 && (
          <div className="flex flex-wrap gap-1">
            {demos.map((d, k) => (
              <button
                key={d.id}
                type="button"
                aria-label={t.demoPick.replace('{name}', exerciseName(d.id, lang, demos, t))}
                aria-pressed={k === at}
                onClick={() => {
                  setIndex(k)
                  setAuto(false)
                }}
                className="flex h-6 w-6 items-center sm:w-8"
              >
                <span className={`h-1.5 w-full rounded-full ${k === at ? 'bg-(--gc-accent)' : 'bg-current/15'}`} />
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="col-span-2 grid grid-cols-2 gap-(--gc-space-3) sm:col-span-1 sm:flex sm:flex-wrap">
        <Link to={toPath(PATHS.live)} className={`${big} bg-(--gc-accent) text-(--gc-accent-fg)`}>
          <Radio aria-hidden className="size-5" />
          {t.live}
        </Link>
        <Link to={toPath(PATHS.upload)} className={`${big} bg-(--gc-fg) text-(--gc-page)`}>
          <Upload aria-hidden className="size-5" />
          {t.upload}
        </Link>
      </div>
    </section>
  )
}

/** 第一次使用時 Coach G 請使用者填資料；按了「之後再說」或去填，就記在這個瀏覽器、不再問。 */
const PROFILE_ASK_KEY = 'gc.coach.profileAsk'

function askedBefore(): boolean {
  try {
    return localStorage.getItem(PROFILE_ASK_KEY) !== null
  } catch {
    return true // 瀏覽器不給存：記不住答案，就不要每次都問
  }
}

/**
 * Coach G 打招呼（ROY-783）：一次只講一句。第一次使用：請使用者花一分鐘填資料（去填／之後再說）；之後：「今天練什麼？」。
 * 不是對話框（不擋畫面），只是首頁上面的一段。
 */
function HomeCoach({ t }: { t: T }) {
  const [ask, setAsk] = useState(() => !askedBefore())
  const answer = () => {
    try {
      localStorage.setItem(PROFILE_ASK_KEY, 'answered')
    } catch {
      // 存不進去就只在這次有效
    }
    setAsk(false)
  }
  const action = 'inline-flex min-h-(--gc-tap) items-center rounded-full px-(--gc-space-4) text-(length:--gc-text-sm) font-semibold'
  return (
    <section data-testid="home-coach" data-kind={ask ? 'profile-ask' : 'hello'} className="max-w-xl">
      <CoachG
        size={72}
        say={ask ? t.coachProfile : t.coachHello}
        sayExtra={
          ask && (
            <div className="relative mt-(--gc-space-2) flex flex-wrap gap-(--gc-space-2)">
              <Link to={PATHS.profile} onClick={answer} className={`${action} bg-(--gc-accent) text-(--gc-accent-fg)`}>
                {t.coachProfileGo}
              </Link>
              <button type="button" onClick={answer} className={`${action} border border-current/25`}>
                {t.coachProfileLater}
              </button>
            </div>
          )
        }
      />
    </section>
  )
}

function RecentRow({ s, catalog, t, lang }: { s: Session; catalog: Exercise[]; t: T; lang: Lang }) {
  const when = new Intl.DateTimeFormat(HTML_LANG[lang], { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
  const body = (
    <>
      <span data-testid="set-reps" className="w-12 shrink-0 text-center">
        <span className={`${NUM} block text-[30px]`}>{s.reps_counted}</span>{' '}
        <span className="text-[11px] text-(--gc-muted)">{t.repsUnit}</span>
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-(--gc-space-1)">
        <span className="font-semibold">
          <span data-testid="set-exercise" data-exercise={s.exercise}>
            {exerciseName(s.exercise, lang, catalog, t)}
          </span>
          <span className="font-normal text-(--gc-muted)"> · {t.setIndex.replace('{n}', String(s.set_index))}</span>
        </span>
        <span className="flex flex-wrap gap-1">
          {s.top_errors.length > 0 ? (
            s.top_errors.map((id, i) => (
              <span key={`${i}:${id}`} data-testid="set-error" data-rule={id} className="rounded bg-(--gc-status-fix-bg) px-1.5 py-0.5 text-(length:--gc-text-xs) text-(--gc-fix)">
                {ruleName(id, lang, catalog)}
              </span>
            ))
          ) : (
            <span data-testid="set-no-errors" className="rounded bg-(--gc-status-ok-bg) px-1.5 py-0.5 text-(length:--gc-text-xs) text-(--gc-ok)">
              {t.noErrors}
            </span>
          )}
        </span>
      </span>
      <span className="flex shrink-0 flex-col items-end gap-(--gc-space-1) text-(length:--gc-text-sm) text-(--gc-muted)">
        <time dateTime={s.created_at} className="font-num tabular-nums">
          {when.format(new Date(s.created_at))}
        </time>
        {!s.report_available && (
          <span data-testid="set-no-report" className="inline-flex items-center gap-1 text-(length:--gc-text-xs)">
            <FileMinus aria-hidden className="size-3.5" />
            {t.noReport}
          </span>
        )}
      </span>
      {s.report_available && <ChevronRight aria-hidden className="size-5 shrink-0 text-(--gc-muted)" />}
    </>
  )
  const box = 'flex min-h-(--gc-tap) items-center gap-(--gc-space-3) rounded-(--gc-radius) border border-current/10 bg-(--gc-panel) p-(--gc-space-3)'
  return (
    <li data-testid="recent-set" data-session-id={s.session_id}>
      {s.report_available ? (
        <Link
          to={toPath(PATHS.report, { sessionId: s.session_id })}
          className={`${box} hover:border-(--gc-accent) focus-visible:outline-2 focus-visible:outline-(--gc-accent)`}
        >
          {body}
        </Link>
      ) : (
        <div className={box}>{body}</div>
      )}
    </li>
  )
}

/** 總覽：Coach G 打招呼、大小人輪流示範＋即時／上傳兩顆大按鈕、三個大數字（組數、次數、最常要改）、最近 4 組。資料：目錄＋這位使用者的紀錄。 */
export default function HomePage() {
  const t = useStrings(strings)
  const s = useStrings(shell)
  const lang = useLang()
  const userId = useSetting('userId')
  const catalog = useGet<z.output<typeof Catalog>>('/api/exercises')
  const history = useGet<z.output<typeof History>>('/api/users/{user_id}/sessions', { user_id: userId })
  const exercises = catalog.data?.exercises ?? []
  const sets = history.data?.sessions ?? []
  const top = topError(sets)
  const loaded = history.data !== null
  const dash = (n: number) => (loaded ? n : '—')

  return (
    <section className={`flex flex-col gap-(--gc-space-6) ${WIDE}`}>
      <header className="flex flex-col gap-(--gc-space-2)">
        <h1 className={`${NUM} text-[32px] tracking-wide uppercase lg:text-[44px]`}>{s.homeTitle}</h1>
        <p className="text-[15px] text-(--gc-muted)">{s.homeIntro}</p>
      </header>

      <HomeCoach t={t} />

      <Hero catalog={catalog.data?.exercises ?? null} t={t} lang={lang} />

      <div className="grid grid-cols-2 gap-(--gc-space-3) sm:grid-cols-3 [&>div>div]:h-full">
        <div data-testid="stat-sets">
          <StatCard label={t.statSets} value={dash(sets.length)} accent />
        </div>
        <div data-testid="stat-reps">
          {/* StatCard 的單位是緊接數字的另一個 span（只靠 ml-1 隔開），複製或報讀會黏成「10reps」：單位前放一個真的空格 */}
          <StatCard label={t.statReps} value={dash(sets.reduce((n, x) => n + x.reps_counted, 0))} unit={` ${t.repsUnit}`} />
        </div>
        <div data-testid="stat-top" data-rule={top?.[0]} className="col-span-2 sm:col-span-1">
          <StatCard
            label={t.statTop}
            value={<span className="text-[28px]">{top ? ruleName(top[0], lang, exercises) : '—'}</span>}
            note={top ? (top[1] === 1 ? t.topNoteOne : t.topNote.replace('{n}', String(top[1]))) : loaded ? t.topNone : undefined}
          />
        </div>
      </div>

      <section aria-labelledby="home-recent">
        <SectionTitle
          right={
            <Link to={PATHS.history} className="inline-flex items-center gap-0.5 hover:text-(--gc-accent)">
              {t.allHistory}
              <ChevronRight aria-hidden className="size-4" />
            </Link>
          }
        >
          <span id="home-recent">{t.recent}</span>
        </SectionTitle>
        {history.error ? (
          <div role="alert" className="flex flex-wrap items-center gap-(--gc-space-2) text-(--gc-status-fix)">
            {t.loadFailed.replace('{msg}', describe(history.error))}
            <button type="button" onClick={history.reload} className="min-h-(--gc-tap) rounded-full border border-current/30 px-(--gc-space-4) text-(--gc-fg)">
              {t.retry}
            </button>
          </div>
        ) : !loaded ? (
          <p className="text-(--gc-muted)">{t.loading}</p>
        ) : sets.length === 0 ? (
          <p data-testid="recent-empty" className="text-(--gc-muted)">
            {t.noSets}
          </p>
        ) : (
          <ul data-testid="recent-sets" className="flex flex-col gap-(--gc-space-2)">
            {sets.slice(0, RECENT).map((x) => (
              <RecentRow key={x.session_id} s={x} catalog={exercises} t={t} lang={lang} />
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="home-legend" className="flex flex-wrap items-center gap-(--gc-space-2) text-(length:--gc-text-sm)">
        <h2 id="home-legend" className="mr-(--gc-space-1) text-(--gc-muted)">
          {s.legendTitle}
        </h2>
        <Status kind="ok" />
        <Status kind="fix" />
        <Status kind="unknown" />
      </section>
    </section>
  )
}
