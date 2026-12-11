import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { Status } from '@/app/Status'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useStrings } from '@/lib/i18n'
import {
  CHECK_IDS,
  envInfo,
  guard,
  peerConnection,
  pickInfo,
  recorderFormats,
  requestWakeLock,
  runCameraChecks,
  unlockInGesture,
  type CheckId,
  type Env,
  type Result,
} from './checks'
import { kindOf } from './logic'
import strings from './strings'

const fresh = () => Object.fromEntries(CHECK_IDS.map((id) => [id, { status: 'pending' }])) as Record<CheckId, Result>
const LABEL = { ok: 'ran', fix: 'problem', unknown: 'unsupported' } as const
type Wake = { since: number; releasedAt: number | null }

/** 檢查頁（X17）：測展示手機的錄影格式、選片、螢幕喚醒、聲音會不會停相機。結果是一段 JSON，由人複製貼回。 */
export default function ProbePage() {
  const t = useStrings(strings)
  const video = useRef<HTMLVideoElement>(null)
  const audio = useRef<HTMLAudioElement | null>(null)
  const picker = useRef<HTMLInputElement>(null)
  const sentinel = useRef<WakeLockSentinel | null>(null)
  const abort = useRef<AbortController | null>(null)
  const [label, setLabel] = useState('')
  const [env, setEnv] = useState<Env | null>(null)
  const [checks, setChecks] = useState(fresh)
  const [phase, setPhase] = useState<'idle' | 'running' | 'done'>('idle')
  const [wake, setWake] = useState<Wake | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [copy, setCopy] = useState<'idle' | 'copied' | 'failed'>('idle')
  const set = (id: CheckId, r: Result) => setChecks((c) => ({ ...c, [id]: r }))

  // 離開頁面：放掉螢幕喚醒（不然整個網站都不會自動鎖屏），也不再開相機。
  useEffect(
    () => () => {
      abort.current?.abort()
      void sentinel.current?.release().catch(() => {})
      sentinel.current = null
    },
    [],
  )

  // 螢幕喚醒還在時每秒更新秒數：人看得到「亮了多久」，結果裡也有。
  useEffect(() => {
    if (!wake || wake.releasedAt) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [wake])

  function runAll() {
    // 這三件要在點擊當下做（iOS 只認點擊當下）：解鎖聲音與語音、要求螢幕喚醒。
    const player = (audio.current ??= new Audio())
    unlockInGesture(player)
    // 上一輪的螢幕喚醒先放掉：它的 release 不算這一輪的（聽的人會先比對 sentinel.current）。
    const old = sentinel.current
    sentinel.current = null
    void old?.release().catch(() => {})
    const wakeLock = requestWakeLock()
    const controller = (abort.current = new AbortController())
    setWake(null)
    setPhase('running')
    setChecks((c) => ({ ...fresh(), pick: c.pick }))
    setCopy('idle')
    void (async () => {
      try {
        setEnv(await envInfo())
        const { result, sentinel: s, grantedAt } = await wakeLock
        if (s) {
          sentinel.current = s
          s.addEventListener('release', () => {
            if (sentinel.current === s) setWake({ since: grantedAt, releasedAt: Date.now() })
          })
          // 拿到之後、掛上監聽之前就被放掉的，也要記成放掉了
          setNow(Date.now())
          setWake({ since: grantedAt, releasedAt: s.released ? Date.now() : null })
        }
        set('wakeLock', result)
        set('recorderFormats', await guard(recorderFormats))
        set('peerConnection', await guard(peerConnection))
        if (video.current) await runCameraChecks(video.current, player, set, controller.signal)
      } finally {
        setPhase('done')
      }
    })()
  }

  async function onPick(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    set('pick', { status: 'pending' })
    set('pick', await guard(() => pickInfo(file)))
  }

  // 被放掉的時間是 release 事件處理到的時間：手機已經鎖屏時，要等解鎖後才處理，所以這個秒數是上限。
  const heldSeconds = wake ? Math.max(0, Math.round(((wake.releasedAt ?? now) - wake.since) / 1000)) : 0
  const wakeLock =
    wake && checks.wakeLock.status === 'ok'
      ? { ...checks.wakeLock, heldSeconds, releasedByBrowser: wake.releasedAt !== null }
      : checks.wakeLock
  const json = JSON.stringify({ probe: 'X17', version: 1, label, env, checks: { ...checks, wakeLock } }, null, 2)

  async function copyJson() {
    try {
      await navigator.clipboard.writeText(json)
      setCopy('copied')
    } catch {
      setCopy('failed')
    }
  }

  return (
    <section data-testid="probe" data-phase={phase} className="flex flex-col gap-(--gc-space-4)">
      <h1 className="text-(length:--gc-text-2xl) font-bold">{t.title}</h1>
      <p>{t.intro}</p>
      <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.privacy}</p>
      <label className="flex flex-col gap-(--gc-space-1)">
        <span className="text-(length:--gc-text-sm)">{t.label}</span>
        <Input value={label} onChange={(e) => setLabel(e.target.value)} />
      </label>
      <div className="flex flex-wrap gap-(--gc-space-2)">
        <Button variant="outline" onClick={() => picker.current?.click()} disabled={phase === 'running'}>
          {t.pick}
        </Button>
        <input ref={picker} type="file" accept="video/*" hidden data-testid="probe-pick" onChange={onPick} />
        <Button onClick={runAll} disabled={phase === 'running'}>
          {t.run}
        </Button>
      </div>
      <p role="status">{phase === 'running' ? t.running : phase === 'done' ? t.done : ''}</p>
      <video ref={video} aria-label={t.preview} muted playsInline className="aspect-video w-40 rounded-(--gc-radius) bg-black" />
      {wake && <p>{(wake.releasedAt ? t.wakeReleased : t.wakeHeld).replace('{s}', String(heldSeconds))}</p>}
      <ul className="flex flex-col gap-(--gc-space-2)">
        {CHECK_IDS.map((id) => {
          const kind = kindOf(checks[id])
          return (
            <li key={id} data-check={id} className="flex items-center justify-between gap-(--gc-space-2)">
              <span>{t[`check_${id}`]}</span>
              {kind ? <Status kind={kind} label={t[LABEL[kind]]} /> : <span className="text-(--gc-muted)">{t.notRun}</span>}
            </li>
          )
        })}
      </ul>
      <div className="flex flex-col items-start gap-(--gc-space-1)">
        <Button variant="outline" onClick={copyJson}>
          {copy === 'copied' ? t.copied : t.copy}
        </Button>
        {copy === 'failed' && <p role="alert">{t.copyFailed}</p>}
      </div>
      <pre
        data-testid="probe-json"
        className="overflow-x-auto rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-2) text-(length:--gc-text-xs) break-all whitespace-pre-wrap select-all"
      >
        {json}
      </pre>
    </section>
  )
}
