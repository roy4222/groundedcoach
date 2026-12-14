import { Dumbbell, History, LayoutDashboard, Radio, ScrollText, Settings, Upload, UserRound, type LucideIcon } from 'lucide-react'
import { Suspense, useEffect, useSyncExternalStore } from 'react'
import { Link, Navigate, NavLink, Route, Routes } from 'react-router'
import { PATHS, toPath } from '@/app/paths'
import { globals, routes } from '@/app/registry'
import { Status } from '@/app/Status'
import shell from '@/app/strings'
import { useSetting } from '@/app/user'
import { HTML_LANG, useLang, useStrings } from '@/lib/i18n'
import { getCurrentLiveLog, isLivePageOpen, liveLogJobId, subscribeLiveLog } from '@/lib/live/liveLog'

/** AI 流程紀錄的入口（ROY-796）：即時頁這組拿過 200 時直接進這組（/agent-log/web-<set_key>），不然進入口頁。 */
const AGENT_LOG = 'agentLog'

/**
 * 導覽固定 8 項（Spec「頁面與路由」），不吃 route.tsx 的 nav：即時、動作的頁之後才註冊（T4、T6a），
 * 在那之前點了會到找不到頁（回首頁）。設定排最後，寬螢幕時貼在左側導覽的最下面。
 * 「我的資料」（/profile）是 ROY-783 加的：頁早就有了，以前導覽列沒有入口，使用者找不到。
 * 「AI 流程紀錄」是 ROY-796 加的（Boss 找不到 log、想隨時看 MCP 狀態）。手機窄於 360 px 時底部放不下第 8 項
 * （每項至少 44 px），改放頁首右上角（HeaderAgentLog）。
 */
const NAV: { to: string; label: keyof (typeof shell)['en']; Icon: LucideIcon; end?: boolean }[] = [
  { to: PATHS.home, label: 'nav_overview', Icon: LayoutDashboard, end: true },
  { to: toPath(PATHS.live), label: 'nav_live', Icon: Radio },
  { to: toPath(PATHS.upload), label: 'nav_upload', Icon: Upload },
  { to: PATHS.history, label: 'nav_history', Icon: History },
  { to: PATHS.exercises, label: 'nav_exercises', Icon: Dumbbell },
  { to: PATHS.profile, label: 'nav_profile', Icon: UserRound },
  { to: AGENT_LOG, label: 'nav_agentLog', Icon: ScrollText },
  { to: PATHS.settings, label: 'nav_settings', Icon: Settings },
]

/**
 * AI 流程紀錄要連到哪：即時頁這組拿過 200 就是這組，不然是入口頁。
 * 即時頁開著時用新分頁開（審查 P2-3）：同分頁切過去即時頁會卸載，這組做到一半的就丟了。其他頁照舊同分頁。
 */
function useAgentLogLink(): { to: string; newTab: { target: '_blank'; rel: 'noopener' } | Record<string, never> } {
  const live = useSyncExternalStore(subscribeLiveLog, getCurrentLiveLog)
  const onLive = useSyncExternalStore(subscribeLiveLog, isLivePageOpen)
  return {
    to: live ? toPath(PATHS.agentLog, { jobId: liveLogJobId(live) }) : PATHS.agentLogHome,
    newTab: onLive ? { target: '_blank', rel: 'noopener' } : {},
  }
}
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

/**
 * 寬度 ≥ 1024：左側 68px 細導覽（圖示＋短字）；更窄：固定在畫面底部的一排圖示（窄於 360 px 只留圖示，字藏給螢幕報讀）。
 * 連結的名字就是字（螢幕報讀、e2e 都靠它找）；圖示只是裝飾。
 */
function MainNav() {
  const t = useStrings(shell)
  const agentLog = useAgentLogLink()
  return (
    <nav
      aria-label={t.navLabel}
      className="fixed inset-x-0 bottom-0 z-30 border-t border-(--gc-border) bg-(--gc-rail) lg:inset-y-0 lg:right-auto lg:flex lg:w-(--gc-rail-w) lg:flex-col lg:items-center lg:gap-(--gc-space-3) lg:border-t-0 lg:border-r lg:py-(--gc-space-3)"
    >
      <div
        aria-hidden
        className="hidden size-10 shrink-0 place-items-center rounded-lg bg-(--gc-accent) font-num text-(length:--gc-text-lg) font-bold text-(--gc-accent-fg) lg:grid"
      >
        GC
      </div>
      <ul className="flex h-(--gc-nav-height) items-stretch justify-around lg:h-auto lg:w-full lg:flex-1 lg:flex-col lg:items-center lg:justify-start lg:gap-(--gc-space-1)">
        {NAV.map(({ to, label, Icon, end }) => (
          <li key={to} className={`flex flex-1 lg:w-14 lg:flex-none lg:last:mt-auto ${to === AGENT_LOG ? 'max-[359px]:hidden' : ''}`}>
            <NavLink
              to={to === AGENT_LOG ? agentLog.to : to}
              {...(to === AGENT_LOG ? agentLog.newTab : {})}
              end={end}
              className={({ isActive }) =>
                `flex min-h-(--gc-tap) min-w-(--gc-tap) flex-1 flex-col items-center justify-center gap-0.5 rounded-lg px-0.5 py-(--gc-space-1) text-[10px] font-medium whitespace-nowrap lg:px-(--gc-space-1) lg:text-(length:--gc-text-2xs) ${isActive ? 'bg-(--gc-rail-active) text-(--gc-accent)' : 'text-(--gc-muted) hover:text-(--gc-fg)'}`
              }
            >
              <Icon aria-hidden className="size-5" />
              {/* 窄於 360 px（7 項的英文字擠不下）只留圖示；字照樣給螢幕報讀，也還是連結的名稱。
                  底部一排 8 項（ROY-796）每項只剩約 45–49 px：字縮成 10 px、不換行（「我的資料」以前會斷成兩行） */}
              <span className="max-[359px]:sr-only">{t[label]}</span>
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  )
}

/** 窄於 360 px：底部導覽放不下 AI 流程紀錄，放在頁首右上角（44 px 的圖示鈕，名字給螢幕報讀）。 */
function HeaderAgentLog() {
  const t = useStrings(shell)
  const { to, newTab } = useAgentLogLink()
  return (
    <NavLink
      to={to}
      {...newTab}
      data-testid="header-agent-log"
      aria-label={t.nav_agentLog}
      className={({ isActive }) =>
        `hidden min-h-(--gc-tap) min-w-(--gc-tap) place-items-center rounded-lg max-[359px]:grid ${isActive ? 'bg-(--gc-rail-active) text-(--gc-accent)' : 'text-(--gc-muted)'}`
      }
    >
      <ScrollText aria-hidden className="size-5" />
    </NavLink>
  )
}

export default function App() {
  const t = useStrings(shell)
  const lang = useLang()
  useEffect(() => {
    document.documentElement.lang = HTML_LANG[lang]
    document.title = t.appName
  }, [lang, t])

  return (
    <div className="min-h-dvh bg-(--gc-page) pb-(--gc-nav-height) text-(--gc-fg) lg:pb-0 lg:pl-(--gc-rail-w)">
      <MainNav />
      <header className="sticky top-0 z-10 border-b border-(--gc-border) bg-(--gc-page)">
        <div className="mx-auto flex max-w-(--gc-content-max) items-center gap-(--gc-space-3) px-(--gc-space-4) py-(--gc-space-3)">
          <Link to={PATHS.home} className="flex flex-1 flex-col">
            <span className="font-num text-(length:--gc-text-xl) font-bold uppercase leading-none tracking-wide">{t.appName}</span>
            <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.tagline}</span>
          </Link>
          <ModeBadge />
          <HeaderAgentLog />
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
