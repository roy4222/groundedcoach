import { describe, expect, it } from 'vitest'
import { cameraErrorKind, canRecordInPage, extensionFor, MIME_CANDIDATES, pickMimeType, RECORD_CONSTRAINTS } from './camera'

describe('RECORD_CONSTRAINTS', () => {
  it('後鏡頭、1280×720、不收音', () => {
    expect(RECORD_CONSTRAINTS.audio).toBe(false)
    expect(RECORD_CONSTRAINTS.video).toEqual({
      facingMode: { ideal: 'environment' },
      width: { ideal: 1280 },
      height: { ideal: 720 },
    })
  })
})

describe('pickMimeType', () => {
  it('先試 mp4，再試 webm', () => {
    expect(MIME_CANDIDATES[0]).toBe('video/mp4')
    const asked: string[] = []
    expect(pickMimeType((t) => (asked.push(t), true))).toBe('video/mp4')
    expect(asked).toEqual(['video/mp4'])
  })

  it('不支援 mp4 時用第一個支援的 webm', () => {
    expect(pickMimeType((t) => t.startsWith('video/webm;codecs=vp8') || t === 'video/webm')).toBe('video/webm;codecs=vp8')
  })

  it('都不支援、或查詢丟錯時回 null（改用選片上傳）', () => {
    expect(pickMimeType(() => false)).toBeNull()
    expect(
      pickMimeType(() => {
        throw new Error('nope')
      }),
    ).toBeNull()
  })

  it('副檔名跟著格式', () => {
    expect(extensionFor('video/mp4')).toBe('mp4')
    expect(extensionFor('video/mp4;codecs=avc1')).toBe('mp4')
    expect(extensionFor('video/webm;codecs=vp9')).toBe('webm')
  })
})

describe('cameraErrorKind', () => {
  const err = (name: string) => Object.assign(new Error(name), { name })

  it.each([
    ['NotAllowedError', 'denied'],
    ['SecurityError', 'denied'],
    ['NotFoundError', 'no_camera'],
    ['OverconstrainedError', 'no_camera'],
    ['NotReadableError', 'busy'],
    ['TypeError', 'unsupported'],
    ['WhateverError', 'unknown'],
  ] as const)('%s → %s', (name, kind) => {
    expect(cameraErrorKind(err(name))).toBe(kind)
  })

  it('不是錯誤物件也不會丟錯', () => {
    expect(cameraErrorKind(null)).toBe('unknown')
    expect(cameraErrorKind('boom')).toBe('unknown')
  })
})

describe('canRecordInPage', () => {
  const MediaRecorder = class {}
  const getUserMedia = () => Promise.resolve()

  it('有 MediaRecorder 也有相機 API 才行', () => {
    const g = (extra: object) => extra as unknown as typeof globalThis
    expect(canRecordInPage(g({ MediaRecorder, navigator: { mediaDevices: { getUserMedia } } }))).toBe(true)
    // 舊 iOS：沒有 MediaRecorder
    expect(canRecordInPage(g({ navigator: { mediaDevices: { getUserMedia } } }))).toBe(false)
    // 不是 https 時瀏覽器不給 mediaDevices
    expect(canRecordInPage(g({ MediaRecorder, navigator: {} }))).toBe(false)
    expect(canRecordInPage(g({}))).toBe(false)
  })
})
