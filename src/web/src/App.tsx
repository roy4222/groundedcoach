import { Suspense, useEffect } from 'react'
import { Link, Navigate, NavLink, Route, Routes } from 'react-router'
import { PATHS } from '@/app/paths'
import { globals, navEntries, routes } from '@/app/registry'
import { Status } from '@/app/Status'
import shell from '@/app/strings'
import { useSetting } from '@/app/user'
import { HTML_LANG, useLang, useStrings } from '@/lib/i18n'

const nav = navEntries(routes)
const hasHome = routes.some((r) => r.path === PATHS.home)
const MODE_COLOR = { mock: 'bg-(--gc-mode-mock)', live: 'bg-(--gc-mode-live)', replay: 'bg-(--gc-mode-replay)' }

/** 頁首一直看得到目前接哪個資料來源（文字＋顏色）。 */
function ModeBadge() {
  const t = useStrings(shell)
  const mode = useSetting('mode')
  return (
    <span
      data-testid="mode-badge"
      data-mode={mode}
      title={t.modeLabel}
      className={`rounded-full px-(--gc-space-3) py-(--gc-space-1) text-(length:--gc-text-xs) font-semibold uppercase tracking-wide text-white ${MODE_COLOR[mode]}`}
    >
      <span className="sr-only">{t.modeLabel}: </span>
      {t[`mode_${mode}`]}
    </span>
  )
}

/** 首頁框架：還沒有畫面票接手 `/` 時顯示。 */
function Home() {
  const t = useStrings(shell)
  return (
    <section className="flex flex-col gap-(--gc-space-4)">
      <h1 className="text-(length:--gc-text-2xl) font-bold leading-tight">{t.homeTitle}</h1>
      <p className="text-(--gc-muted)">{t.homeIntro}</p>
      <div className="rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4)">
        <h2 className="mb-(--gc-space-2) text-(length:--gc-text-sm) font-semibold">{t.legendTitle}</h2>
        <div className="flex flex-wrap gap-(--gc-space-2)">
          <Status kind="ok" />
          <Status kind="fix" />
          <Status kind="unknown" />
        </div>
      </div>
    </section>
  )
}

export default function App() {
  const t = useStrings(shell)
  const lang = useLang()
  const items = [
    ...(hasHome ? [] : [{ path: PATHS.home, label: t.navHome }]),
    ...nav.map((r) => ({ path: r.path, label: r.nav.label[lang] })),
  ]
  useEffect(() => {
    document.documentElement.lang = HTML_LANG[lang]
    document.title = t.appName
  }, [lang, t])

  return (
    <div className="min-h-dvh bg-(--gc-bg) pb-(--gc-nav-height) text-(--gc-fg) md:pb-0">
      <header className="sticky top-0 z-10 border-b border-(--gc-border) bg-(--gc-surface)">
        <div className="mx-auto flex max-w-(--gc-content-max) items-center gap-(--gc-space-3) px-(--gc-space-4) py-(--gc-space-3)">
          <Link to={PATHS.home} className="flex flex-1 flex-col">
            <span className="text-(length:--gc-text-lg) font-bold">{t.appName}</span>
            <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.tagline}</span>
          </Link>
          {/* 手機：固定在畫面底部；寬螢幕：放在頁首 */}
          <nav
            aria-label={t.navLabel}
            className="fixed inset-x-0 bottom-0 z-10 border-t border-(--gc-border) bg-(--gc-surface) md:static md:border-0"
          >
            <ul className="flex h-(--gc-nav-height) items-stretch justify-around md:h-auto md:gap-(--gc-space-2)">
              {items.map(({ path, label }) => (
                <li key={path} className="flex">
                  <NavLink
                    to={path}
                    end
                    className={({ isActive }) =>
                      `flex min-h-(--gc-tap) min-w-(--gc-tap) items-center px-(--gc-space-4) text-(length:--gc-text-sm) font-medium ${isActive ? 'font-semibold text-(--gc-accent) underline decoration-2 underline-offset-8' : 'text-(--gc-muted)'}`
                    }
                  >
                    {label}
                  </NavLink>
                </li>
              ))}
            </ul>
          </nav>
          <ModeBadge />
        </div>
      </header>
      <main className="mx-auto max-w-(--gc-content-max) px-(--gc-space-4) py-(--gc-space-6)">
        <Suspense fallback={<p className="text-(--gc-muted)">{t.loading}</p>}>
          <Routes>
            {routes.map(({ path, Component }) => (
              <Route key={path} path={path} element={<Component />} />
            ))}
            {!hasHome && <Route path={PATHS.home} element={<Home />} />}
            <Route path="*" element={<Navigate to={PATHS.home} replace />} />
          </Routes>
        </Suspense>
      </main>
      {globals.map(({ file, Component }) => (
        <Component key={file} />
      ))}
    </div>
  )
}
