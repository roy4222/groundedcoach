import { afterEach, describe, expect, it } from 'vitest'
import { emit } from '@/lib/events'
import {
  MAX_SESSION_CLIPS,
  clearPendingClip,
  getClipForSession,
  getPendingClip,
  resetClipStore,
  setPendingClip,
} from './clipStore'

const blob = (s: string) => new Blob([s], { type: 'video/webm' })

describe('clipStore', () => {
  afterEach(resetClipStore)

  it('放進待上傳的影片，取得回來；File 沿用檔名', () => {
    expect(getPendingClip()).toBeNull()
    const file = new File(['x'], 'set1.webm', { type: 'video/webm' })
    setPendingClip(file, { exercise: 'bicep_curl' })
    expect(getPendingClip()).toMatchObject({ blob: file, name: 'set1.webm', exercise: 'bicep_curl', jobId: null })
    clearPendingClip()
    expect(getPendingClip()).toBeNull()
  })

  it('job_done（done）把待上傳的影片對到 session，待上傳清掉', () => {
    const b = blob('a')
    setPendingClip(b, { jobId: 'job-1' })
    emit('job_done', { jobId: 'job-1', state: 'done', sessionId: 's-1' })
    expect(getClipForSession('s-1')).toBe(b)
    expect(getPendingClip()).toBeNull()
  })

  it('failed 不對、留著給重試；別的工作完成也不動', () => {
    const b = blob('a')
    setPendingClip(b, { jobId: 'job-1' })
    emit('job_done', { jobId: 'job-1', state: 'failed', sessionId: null })
    emit('job_done', { jobId: 'job-2', state: 'done', sessionId: 's-2' })
    expect(getPendingClip()?.blob).toBe(b)
    expect(getClipForSession('s-2')).toBeNull()
  })

  it(`最多記 ${MAX_SESSION_CLIPS} 支，舊的先丟`, () => {
    for (let i = 0; i <= MAX_SESSION_CLIPS; i++) {
      setPendingClip(blob(String(i)))
      emit('job_done', { jobId: `job-${i}`, state: 'done', sessionId: `s-${i}` })
    }
    expect(getClipForSession('s-0')).toBeNull()
    for (let i = 1; i <= MAX_SESSION_CLIPS; i++) expect(getClipForSession(`s-${i}`)).not.toBeNull()
  })
})
