import { describe, expect, it } from 'vitest'
import { cameraVerdict, kindOf, MIME_CANDIDATES, orientationOf, pickMime, supportedMimes, toneWav } from './logic'

describe('pickMime', () => {
  it('有 mp4 就挑第一個 mp4（後端與 iOS 都吃 mp4），沒有才挑別的', () => {
    const supported = new Set(['video/webm;codecs=vp8', 'video/mp4', 'video/webm'])
    expect(pickMime((t) => supported.has(t))).toBe('video/mp4')
  })
  it('沒有 mp4 時照清單順序挑第一個支援的', () => {
    const supported = new Set(['video/webm', 'video/webm;codecs=vp8'])
    expect(pickMime((t) => supported.has(t))).toBe('video/webm;codecs=vp8')
  })
  it('全部不支援回空字串（交給瀏覽器預設）', () => {
    expect(pickMime(() => false)).toBe('')
  })
  it('isTypeSupported 丟錯也當不支援', () => {
    expect(
      pickMime(() => {
        throw new Error('boom')
      }),
    ).toBe('')
  })
  it('候選清單 mp4 在前、不重複', () => {
    expect(new Set(MIME_CANDIDATES).size).toBe(MIME_CANDIDATES.length)
    expect(MIME_CANDIDATES[0]).toMatch(/^video\/mp4/)
  })
})

describe('supportedMimes', () => {
  it('照候選清單順序列出支援的；丟錯的當不支援', () => {
    const isSupported = (t: string) => {
      if (t === 'video/webm;codecs=h264') throw new Error('boom')
      return t === 'video/webm' || t === 'video/mp4'
    }
    expect(supportedMimes(isSupported)).toEqual(['video/mp4', 'video/webm'])
  })
})

describe('orientationOf', () => {
  it.each([
    [720, 1280, 'portrait'],
    [1280, 720, 'landscape'],
    [640, 640, 'square'],
    [0, 0, null],
    [Number.NaN, 720, null],
  ])('%s×%s → %s', (w, h, want) => {
    expect(orientationOf(w, h)).toBe(want)
  })
})

describe('toneWav', () => {
  it('產生 8-bit 單聲道 WAV：檔頭正確、長度等於取樣數', () => {
    const wav = toneWav(0.5, 440, 8000)
    const text = (from: number, to: number) => String.fromCharCode(...wav.slice(from, to))
    const view = new DataView(wav.buffer)
    expect(text(0, 4)).toBe('RIFF')
    expect(text(8, 12)).toBe('WAVE')
    expect(text(36, 40)).toBe('data')
    expect(view.getUint32(24, true)).toBe(8000) // sample rate
    expect(view.getUint16(34, true)).toBe(8) // bits per sample
    expect(view.getUint32(40, true)).toBe(4000) // data bytes = 0.5 s × 8000
    expect(wav.length).toBe(44 + 4000)
    expect(view.getUint32(4, true)).toBe(wav.length - 8)
  })
  it('頻率 0 是靜音（全部 128），有頻率時會有起伏', () => {
    expect(new Set(toneWav(0.1, 0, 8000).slice(44))).toEqual(new Set([128]))
    expect(new Set(toneWav(0.1, 440, 8000).slice(44)).size).toBeGreaterThan(10)
  })
})

describe('cameraVerdict', () => {
  const live = { events: [] as { type: string; atS: number }[], readyStateAfter: 'live', framesAfter1s: 25 }
  it('沒有 mute／ended、軌還是 live、之後還有畫面 → 相機沒被打斷', () => {
    expect(cameraVerdict(live)).toBe(true)
  })
  it('收到 mute 就算被打斷（WebKit bug 218815 的症狀）', () => {
    expect(cameraVerdict({ ...live, events: [{ type: 'mute', atS: 1.2 }] })).toBe(false)
  })
  it('軌結束或之後沒有畫面也算被打斷', () => {
    expect(cameraVerdict({ ...live, events: [{ type: 'ended', atS: 0.4 }] })).toBe(false)
    expect(cameraVerdict({ ...live, readyStateAfter: 'ended' })).toBe(false)
    expect(cameraVerdict({ ...live, framesAfter1s: 0 })).toBe(false)
  })
  it('mute 後又 unmute 仍算被打斷（中間有一段沒畫面）', () => {
    expect(
      cameraVerdict({
        ...live,
        events: [
          { type: 'mute', atS: 1 },
          { type: 'unmute', atS: 2 },
        ],
      }),
    ).toBe(false)
  })
})

describe('kindOf（畫面上的燈號）', () => {
  it('還沒跑沒有燈；不支援是「無法判斷」；檢查本身失敗是「要改」', () => {
    expect(kindOf({ status: 'pending' })).toBeNull()
    expect(kindOf({ status: 'unsupported' })).toBe('unknown')
    expect(kindOf({ status: 'error', error: 'NotAllowedError' })).toBe('fix')
  })
  it('跑完但相機被打斷、螢幕喚醒被拒、影片解不開 → 要改；其餘沒問題', () => {
    expect(kindOf({ status: 'ok', cameraKeptRunning: false })).toBe('fix')
    expect(kindOf({ status: 'ok', granted: false })).toBe('fix')
    expect(kindOf({ status: 'ok', decodable: false })).toBe('fix')
    expect(kindOf({ status: 'ok', cameraKeptRunning: true, granted: true, decodable: true })).toBe('ok')
  })
  it('錄不出 mp4（產出不是 mp4、支援清單沒有 mp4 或是空的）→ 要改：錄影流程假設 mp4', () => {
    expect(kindOf({ status: 'ok', blobType: 'video/webm;codecs=vp8', decodable: true })).toBe('fix')
    expect(kindOf({ status: 'ok', blobType: 'video/mp4; codecs=avc1.42000a', decodable: true })).toBe('ok')
    expect(kindOf({ status: 'ok', supported: [] })).toBe('fix')
    expect(kindOf({ status: 'ok', supported: ['video/webm'] })).toBe('fix')
    expect(kindOf({ status: 'ok', supported: ['video/mp4', 'video/webm'] })).toBe('ok')
  })
  it('聲音或語音沒有正常播完 → 無法判斷（相機沒停不代表沒事，因為根本沒出聲）', () => {
    expect(kindOf({ status: 'ok', audio: 'error:NotAllowedError', cameraKeptRunning: true })).toBe('unknown')
    expect(kindOf({ status: 'ok', speech: 'timeout', speechStarted: false, cameraKeptRunning: true })).toBe('unknown')
    expect(kindOf({ status: 'ok', speech: 'end', cameraKeptRunning: true })).toBe('ok')
  })
  it('相機被打斷優先於「沒出聲」：照樣算要改', () => {
    expect(kindOf({ status: 'ok', speech: 'timeout', cameraKeptRunning: false })).toBe('fix')
  })
})
