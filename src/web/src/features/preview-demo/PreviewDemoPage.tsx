import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { useLang, useStrings } from '@/lib/i18n'
import ExercisePreview, { type PreviewEngine, type PreviewMode } from '@/preview/ExercisePreview'
import { ruleName } from './rule-name'
import strings from './strings'

/**
 * `/preview?move=bicep_curl`：3D 示範的獨立頁。
 * `&mode=error` 一開始就播常見錯誤版；`&fps=1` 顯示更新率與循環秒數（X12 手機量測用，量測腳本也讀這裡）。
 */
export default function PreviewDemoPage() {
  const [params] = useSearchParams()
  const move = params.get('move') ?? 'bicep_curl'
  // 換動作就整個重來（模式、引擎、fps 面板），不會留著上一個動作的名稱或已經 dispose 的引擎。
  return (
    <PreviewDemo
      key={move}
      move={move}
      initialMode={params.get('mode') === 'error' ? 'error' : 'demo'}
      showFps={params.get('fps') === '1'}
    />
  )
}

function PreviewDemo({ move, initialMode, showFps }: { move: string; initialMode: PreviewMode; showFps: boolean }) {
  const t = useStrings(strings)
  const lang = useLang()
  const [mode, setMode] = useState<PreviewMode>(initialMode)
  const [engine, setEngine] = useState<PreviewEngine | null>(null)
  const errors = engine?.currentMotion?.errors ?? []
  /** 實際在播的模式：動作檔沒有錯誤版時，元件會改播示範。 */
  const shownMode: PreviewMode = mode === 'error' && engine !== null && errors.length === 0 ? 'demo' : mode

  return (
    <section className="flex flex-col gap-(--gc-space-4)">
      <h1 className="text-(length:--gc-text-2xl) font-bold">
        {t.title}
        {engine?.currentMotion && <span className="block text-(length:--gc-text-lg) font-medium text-(--gc-muted)">{engine.currentMotion.name[lang]}</span>}
      </h1>
      <p className="text-(--gc-muted)">{t.intro}</p>

      <div role="group" aria-label={t.modeLabel} className="flex gap-(--gc-space-2)">
        {(['demo', 'error'] as const).map((m) => (
          <button
            key={m}
            type="button"
            aria-pressed={shownMode === m}
            disabled={m === 'error' && engine !== null && errors.length === 0}
            onClick={() => setMode(m)}
            className="min-h-(--gc-tap) flex-1 rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-4) font-medium disabled:opacity-50 aria-pressed:border-(--gc-accent) aria-pressed:bg-(--gc-accent) aria-pressed:text-(--gc-accent-fg)"
          >
            {m === 'demo' ? t.modeDemo : t.modeError}
          </button>
        ))}
      </div>

      <div className="flex justify-center">
        <ExercisePreview exerciseId={move} mode={mode} onReady={setEngine} />
      </div>

      {showFps && engine && <FpsPanel engine={engine} />}

      <div className="flex flex-col gap-(--gc-space-2) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4)">
        <h2 className="font-semibold">{t.errorsTitle}</h2>
        {errors.length === 0 ? (
          <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.noErrors}</p>
        ) : (
          <>
            <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.errorsHint}</p>
            <ul className="flex flex-col gap-(--gc-space-1)">
              {errors.map((e) => (
                <li key={e.id} className="text-(length:--gc-text-sm)">
                  <span className="font-medium">{e.name[lang]}</span>{' '}
                  <span className="text-(--gc-muted)" data-rule={e.rule_id}>
                    · {t.errorRule} {ruleName(e.rule_id, lang, e.name[lang])}
                  </span>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </section>
  )
}

/** `?fps=1` 的面板：每半秒讀一次引擎的統計。數字也放在 data-* 給量測腳本讀。 */
function FpsPanel({ engine }: { engine: PreviewEngine }) {
  const t = useStrings(strings)
  const [stats, setStats] = useState(() => engine.getStats())
  useEffect(() => {
    const id = window.setInterval(() => setStats(engine.getStats()), 500)
    return () => window.clearInterval(id)
  }, [engine])
  const target = engine.currentMotion?.loop_sec ?? null
  const errorPct = stats.loopSec !== null && target ? (Math.abs(stats.loopSec - target) / target) * 100 : null

  return (
    <output
      data-testid="fps-panel"
      data-fps={stats.fps}
      data-avg-fps={stats.avgFps.toFixed(2)}
      data-loop-sec={stats.loopSec?.toFixed(4) ?? ''}
      data-target-sec={target ?? ''}
      data-loop-error-pct={errorPct?.toFixed(2) ?? ''}
      data-loops={stats.loops}
      data-elapsed-sec={stats.elapsedSec.toFixed(1)}
      className="flex flex-col gap-(--gc-space-1) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4) font-mono text-(length:--gc-text-sm)"
    >
      <span className="font-sans font-semibold">{t.fpsTitle}</span>
      <span>
        fps {t.fpsNow} {stats.fps} · {t.fpsAvg} {stats.avgFps.toFixed(1)}
      </span>
      <span>
        {stats.loopSec === null
          ? t.fpsWaiting
          : `${t.loopMeasured} ${stats.loopSec.toFixed(3)} ${t.seconds} · ${t.loopTarget} ${target} ${t.seconds} · ${t.loopError} ${errorPct?.toFixed(1)}%`}
      </span>
      <span>
        {t.elapsed} {stats.elapsedSec.toFixed(0)} {t.seconds} · {stats.loops} {t.loops}
      </span>
      <span className="break-all text-(length:--gc-text-xs) text-(--gc-muted)">{navigator.userAgent}</span>
      <button
        type="button"
        onClick={() => {
          engine.resetStats()
          setStats(engine.getStats())
        }}
        className="mt-(--gc-space-2) min-h-(--gc-tap) self-start rounded-(--gc-radius) border border-(--gc-border) px-(--gc-space-4) font-sans"
      >
        {t.restart}
      </button>
    </output>
  )
}
