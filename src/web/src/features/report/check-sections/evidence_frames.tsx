import { useEffect, useState } from 'react'
import { ImageOff } from 'lucide-react'
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { api } from '@/lib/api/client'
import { currentSource } from '@/lib/api/source'
import { useStrings } from '@/lib/i18n'
import { fill } from '../panels/top.strings'
import type { Session } from '../useAnalysisData'
import type { CheckSectionDef, CheckSectionProps } from './index'
import strings from './sections.strings'

type Keyframe = Session['keyframes'][number]
type Frame = { id: string; role: Keyframe['role'] | null }
type Img = { state: 'loading' } | { state: 'ok'; url: string } | { state: 'expired' } | { state: 'failed'; why: string }

const ROLES: Keyframe['role'][] = ['bottom', 'mid', 'top']

/** session 頂層的關鍵幀（一個 session 只讀一次）；讀不到時是 null，改用這一列自己的 keyframes。 */
const sessionKeyframes = new Map<string, Promise<Keyframe[] | null>>()
function loadKeyframes(sessionId: string): Promise<Keyframe[] | null> {
  let p = sessionKeyframes.get(sessionId)
  if (!p) {
    p = api.get<Session>('/api/sessions/{session_id}', { params: { session_id: sessionId } }).then(
      (s) => s.keyframes,
      () => {
        sessionKeyframes.delete(sessionId)
        return null
      },
    )
    sessionKeyframes.set(sessionId, p)
  }
  return p
}

/** 這一下的 3 張：session 的 keyframes 用 rep 篩，照最低點、上升中段、最高點排。 */
function useFrames(sessionId: string, rep: number, fallback: readonly string[]): Frame[] | null {
  const [all, setAll] = useState<Keyframe[] | null | undefined>(undefined)
  useEffect(() => {
    let alive = true
    void loadKeyframes(sessionId).then((k) => alive && setAll(k))
    return () => {
      alive = false
    }
  }, [sessionId])
  if (all === undefined) return null
  if (all === null) return fallback.map((id) => ({ id, role: null }))
  return all.filter((k) => k.rep === rep).sort((a, b) => ROLES.indexOf(a.role) - ROLES.indexOf(b.role))
}

/**
 * 取一張關鍵幀：用 fetch 帶這個來源的標頭（live 有守門標頭，<img src> 帶不了），才分得出狀態碼。
 * 404 或 media_expired（410）＝到期被清掉；其他失敗另寫原因。圖只放在記憶體（object URL），不存。
 */
function useKeyframeImage(sessionId: string, id: string): Img {
  const [img, setImg] = useState<Img>({ state: 'loading' })
  useEffect(() => {
    let alive = true
    let url: string | null = null
    const source = currentSource()
    const href = `${source.base()}/api/sessions/${encodeURIComponent(sessionId)}/keyframes/${encodeURIComponent(id)}`
    void (async () => {
      let next: Img
      try {
        const res = await (source.fetch ?? fetch)(href, { headers: source.headers() })
        if (res.ok) {
          url = URL.createObjectURL(await res.blob())
          next = { state: 'ok', url }
        } else {
          const code = await res
            .json()
            .then((b: { error?: { code?: string } }) => b?.error?.code ?? null)
            .catch(() => null)
          next = res.status === 404 || res.status === 410 || code === 'media_expired' ? { state: 'expired' } : { state: 'failed', why: code ?? `HTTP ${res.status}` }
        }
      } catch (err) {
        next = { state: 'failed', why: err instanceof Error ? err.message : String(err) }
      }
      if (alive) setImg(next)
      else if (url) URL.revokeObjectURL(url)
    })()
    return () => {
      alive = false
      if (url) URL.revokeObjectURL(url)
    }
  }, [sessionId, id])
  return img
}

const box = 'flex aspect-[3/4] w-20 shrink-0 flex-col items-center justify-center gap-0.5 overflow-hidden rounded-sm border border-(--gc-border) p-1 text-center text-(length:--gc-text-xs)'

function FrameThumb({ sessionId, frame, index, label }: { sessionId: string; frame: Frame; index: number; label: string }) {
  const t = useStrings(strings)
  const loaded = useKeyframeImage(sessionId, frame.id)
  const [img, setImg] = useState<Img | null>(null)
  const shown = img ?? loaded
  const name = frame.role ? t[`role_${frame.role}`] : fill(t.frame, { n: index + 1 })
  const caption = <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{name}</span>
  if (shown.state !== 'ok')
    return (
      <figure data-keyframe={frame.id} data-keyframe-state={shown.state} className="flex flex-col items-center gap-0.5">
        <div className={`${box} ${shown.state === 'loading' ? '' : 'border-dashed bg-(--gc-status-unknown-bg) text-(--gc-muted)'}`}>
          {shown.state === 'loading' ? (
            t.loading
          ) : (
            <>
              <ImageOff aria-hidden className="size-4" />
              <span className="font-semibold">{shown.state === 'expired' ? t.expired : t.failed}</span>
            </>
          )}
        </div>
        {caption}
        {shown.state !== 'loading' && (
          <figcaption data-keyframe-why className="max-w-24 text-(length:--gc-text-xs) text-(--gc-muted)">
            {shown.state === 'expired' ? t.expiredWhy : fill(t.failedWhy, { why: shown.why })}
          </figcaption>
        )}
      </figure>
    )
  return (
    <figure data-keyframe={frame.id} data-keyframe-state="ok" className="flex flex-col items-center gap-0.5">
      <Dialog>
        <DialogTrigger asChild>
          <button type="button" aria-label={fill(t.enlarge, { name })} className={`${box} cursor-zoom-in p-0`}>
            <img
              data-keyframe-thumb
              src={shown.url}
              alt={name}
              className="size-full object-cover"
              onError={() => setImg({ state: 'failed', why: 'decode' })}
            />
          </button>
        </DialogTrigger>
        <DialogContent data-keyframe-dialog={frame.id} className="sm:max-w-lg">
          <DialogTitle>{name}</DialogTitle>
          <DialogDescription>{label}</DialogDescription>
          <img data-keyframe-large src={shown.url} alt={name} className="max-h-[70vh] w-full object-contain" />
        </DialogContent>
      </Dialog>
      {caption}
    </figure>
  )
}

/** 證據幀：這一下的關鍵幀縮圖（後端的關鍵幀網址，mock 回占位圖），點了放大；過期或讀不到換成占位框，不出破圖。 */
function EvidenceFrames(props: CheckSectionProps) {
  const t = useStrings(strings)
  const check = props.target === 'check' ? props.check : null
  const frames = useFrames(props.report.session_id, check?.rep ?? 0, check?.keyframes ?? [])
  if (!check) return null
  return (
    <div data-section="evidence_frames" className="flex flex-col gap-(--gc-space-1)">
      <h4 className="text-(length:--gc-text-xs) font-semibold">{t.framesTitle}</h4>
      {frames === null ? (
        <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.loading}</p>
      ) : frames.length === 0 ? (
        <p data-no-frames className="text-(length:--gc-text-xs) text-(--gc-muted)">
          {t.noFrames}
        </p>
      ) : (
        <div className="flex flex-wrap gap-(--gc-space-2)">
          {frames.map((f, i) => (
            <FrameThumb key={f.id} sessionId={props.report.session_id} frame={f} index={i} label={`${check.label} · #${check.rep}`} />
          ))}
        </div>
      )}
    </div>
  )
}

export default { id: 'evidence_frames', order: 30, target: 'check', Component: EvidenceFrames } satisfies CheckSectionDef
