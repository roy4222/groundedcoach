/**
 * 即時頁的錄影片段：一組一段。同意送雲端後才錄；這組結束交出影片（finish），換動作、換來源、離開頁面直接丟掉（discard）。
 * 一段只用一次：下一組由呼叫端再開一段（同一條鏡頭串流可以同時有兩個 MediaRecorder，交接時不會漏）。
 */
import { VIDEO_BITS_PER_SECOND } from '@/lib/camera/camera'

export type Segment = {
  /** 停錄、交出這段影片 */
  finish(): Promise<Blob>
  /** 停錄、丟掉，不交出任何東西 */
  discard(): void
  /** 暫停、繼續錄（即時頁的「暫停」，ROY-781）；不支援的片段不給 */
  pause?(): void
  resume?(): void
}

/** WebM 優先（Chrome、Firefox），Safari 只錄得出 MP4；後端兩種都收。 */
const LIVE_MIME = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm', 'video/mp4'] as const

export function pickLiveMime(isTypeSupported: (type: string) => boolean): string | null {
  return LIVE_MIME.find((type) => {
    try {
      return isTypeSupported(type)
    } catch {
      return false
    }
  }) ?? null
}

/** 錄鏡頭串流；瀏覽器不能錄（沒有 MediaRecorder、沒有串流）回 null。 */
export function recordStream(stream: MediaStream | null): Segment | null {
  if (!stream || typeof MediaRecorder !== 'function') return null
  const mimeType = pickLiveMime((t) => MediaRecorder.isTypeSupported(t))
  const rec = new MediaRecorder(stream, { ...(mimeType ? { mimeType } : {}), videoBitsPerSecond: VIDEO_BITS_PER_SECOND })
  const chunks: Blob[] = []
  rec.ondataavailable = (e) => {
    if (e.data.size > 0) chunks.push(e.data)
  }
  rec.start(1000)
  const blob = () => new Blob(chunks, { type: rec.mimeType || mimeType || 'video/webm' })
  return {
    finish: () =>
      new Promise<Blob>((resolve) => {
        if (rec.state === 'inactive') return resolve(blob())
        rec.onstop = () => resolve(blob())
        rec.stop()
      }),
    discard() {
      rec.ondataavailable = null
      rec.onstop = null
      if (rec.state !== 'inactive') rec.stop()
      chunks.length = 0
    },
    pause: () => rec.state === 'recording' && rec.pause(),
    resume: () => rec.state === 'paused' && rec.resume(),
  }
}

/** 重播骨架點沒有影片：交一個佔位檔（只給 mock 後端和 e2e；真後端會回格式錯誤）。 */
export function placeholderSegment(): Segment {
  return {
    finish: () => Promise.resolve(new Blob(['groundedcoach replay placeholder'], { type: 'video/webm' })),
    discard() {},
  }
}

/** 上傳要有副檔名（後端照檔名存）：錄的檔沒有檔名，照格式給一個。 */
export function asUpload(blob: Blob): File {
  const ext = blob.type.startsWith('video/mp4') ? 'mp4' : 'webm'
  return blob instanceof File ? blob : new File([blob], `live-set.${ext}`, { type: blob.type || `video/${ext}` })
}
