import { describe, expect, it } from 'vitest'
import { Limits as LimitsSchema } from '@contracts/limits'
import { ApiError, ContractError } from '@/lib/api/errors'
import { UNREACHABLE_CODES as JOB_UNREACHABLE_CODES } from '@/features/job/status'
import {
  DEFAULT_LIMITS,
  UNREACHABLE_CODES,
  canRetrySame,
  checkClip,
  fill,
  formatMB,
  formatSec,
  formatSize,
  stageSec,
  typeLabel,
  uploadFailure,
  visibleStages,
} from './checks'

const limitsFixture = import.meta.glob<unknown>('../../../../../contracts/fixtures/limits/default.json', {
  eager: true,
  import: 'default',
})
const limits = DEFAULT_LIMITS
const ok = { size: 5_000_000, type: 'video/webm' }

describe('checkClip（上傳前守門）', () => {
  it('合規的影片＋有同意：沒有問題', () => {
    expect(checkClip(ok, 12, true, limits)).toEqual([])
  })

  it('大小剛好等於上限可以送，多 1 位元組就擋', () => {
    expect(checkClip({ ...ok, size: limits.max_bytes }, 12, true, limits)).toEqual([])
    expect(checkClip({ ...ok, size: limits.max_bytes + 1 }, 12, true, limits)).toEqual([
      { kind: 'too_large', bytes: limits.max_bytes + 1, max: limits.max_bytes },
    ])
  })

  it('長度剛好等於上限可以送，超過就擋', () => {
    expect(checkClip(ok, limits.max_duration_sec, true, limits)).toEqual([])
    expect(checkClip(ok, 65, true, limits)).toEqual([{ kind: 'too_long', sec: 65, max: limits.max_duration_sec }])
  })

  it('讀不出長度（null）只檢查大小', () => {
    expect(checkClip(ok, null, true, limits)).toEqual([])
    expect(checkClip({ ...ok, size: 96_000_000 }, null, true, limits).map((p) => p.kind)).toEqual(['too_large'])
  })

  it('沒勾同意就擋', () => {
    expect(checkClip(ok, 12, false, limits)).toEqual([{ kind: 'no_consent' }])
  })

  it('不在 accepted_types 的類型擋；瀏覽器沒給類型（空字串）不擋', () => {
    expect(checkClip({ ...ok, type: 'image/png' }, 12, true, limits).map((p) => p.kind)).toEqual(['bad_type'])
    expect(checkClip({ ...ok, type: '' }, 12, true, limits)).toEqual([])
  })

  it('上限照傳進來的 limits，不寫死', () => {
    const tight = { ...limits, max_bytes: 1_000_000, max_duration_sec: 10 }
    expect(checkClip(ok, 12, true, tight).map((p) => p.kind)).toEqual(['too_large', 'too_long'])
  })

  it('預設上限跟 C1c 的 limits 範例檔一致，且合合約', () => {
    const [fixture] = Object.values(limitsFixture)
    expect(fixture).toBeDefined()
    expect(LimitsSchema.parse(DEFAULT_LIMITS)).toEqual(fixture)
  })
})

describe('uploadFailure（後端回的錯 → 原因）', () => {
  it.each([
    ['too_large', 413, 'too_large'],
    ['http_413', 413, 'too_large'],
    ['rate_limited', 429, 'rate_limited'],
    ['http_429', 429, 'rate_limited'],
    ['unsupported_codec', 415, 'unsupported_codec'],
    ['video_too_long', 422, 'too_long'],
    ['unreachable', null, 'unreachable'],
    ['http_502', 502, 'unreachable'],
    ['http_524', 524, 'unreachable'],
    ['http_521', 521, 'unreachable'],
  ] as const)('%s（%s）→ %s', (code, status, kind) => {
    expect(uploadFailure(new ApiError(code, 'x', status)).kind).toBe(kind)
  })

  it('「連不上」的代碼表跟分析中畫面的同一張；每個代碼都顯示連不上', () => {
    expect([...UNREACHABLE_CODES].sort()).toEqual([...JOB_UNREACHABLE_CODES].sort())
    for (const code of UNREACHABLE_CODES) expect(uploadFailure(new ApiError(code, 'x', null)).kind).toBe('unreachable')
  })

  it('格式不合合約、其他錯誤：帶細節', () => {
    expect(uploadFailure(new ContractError('JobCreated', ['$.job_id: 必填']))).toMatchObject({ kind: 'contract' })
    expect(uploadFailure(new ApiError('internal', 'boom', 500))).toEqual({ kind: 'other', detail: 'internal: boom' })
  })
})

describe('顯示用的小工具', () => {
  it('MB 用十進位、秒數最多一位小數', () => {
    expect(formatMB(95_000_000)).toBe('95')
    expect(formatMB(96_123_456)).toBe('96.1')
    expect(formatSec(60)).toBe('60')
    expect(formatSec(65.04)).toBe('65.0')
    expect(formatSize(40_123)).toBe('40 KB')
    expect(formatSize(200)).toBe('1 KB')
    expect(formatSize(5_200_000)).toBe('5.2 MB')
  })

  it("超過上限的值用 'up' 無條件進位，不會顯示成跟上限一樣", () => {
    expect(formatMB(95_020_000, 'up')).toBe('95.1')
    expect(formatMB(95_100_000, 'up')).toBe('95.1')
    expect(formatMB(96_000_000, 'up')).toBe('96')
    expect(formatSec(60.03, 'up')).toBe('60.1')
    expect(formatSec(60.95, 'up')).toBe('61.0')
    expect(formatSec(65, 'up')).toBe('65')
  })

  it('fill 代入 {名字}，沒給的保留', () => {
    expect(fill('上限 {max} MB，{x}', { max: 95 })).toBe('上限 95 MB，{x}')
  })

  it('typeLabel', () => {
    expect(['video/mp4', 'video/quicktime', 'video/webm', 'video/x-matroska'].map(typeLabel)).toEqual([
      'MP4',
      'MOV',
      'WebM',
      'X-MATROSKA',
    ])
  })
})

describe('同一頁的進度（ROY-763）', () => {
  it('跳過的步驟不列，其他狀態照順序留著', () => {
    const stages = ['done', 'skipped', 'running', 'pending', 'failed', 'skipped'].map((state, i) => ({ id: `s${i}`, state }))
    expect(visibleStages(stages).map((s) => s.id)).toEqual(['s0', 's2', 's3', 's4'])
  })

  it('步驟耗時換成秒（一位小數）；沒量到回 null', () => {
    expect([820, 9650, 1, 0].map(stageSec)).toEqual(['0.8', '9.7', '0.0', '0.0'])
    expect(stageSec(null)).toBeNull()
  })

  it('檔案本身的問題不給「重試」同一支；連不上、太頻繁才給', () => {
    expect(canRetrySame({ kind: 'unreachable' })).toBe(true)
    expect(canRetrySame({ kind: 'rate_limited' })).toBe(true)
    expect(canRetrySame({ kind: 'other', detail: 'x' })).toBe(true)
    for (const kind of ['too_large', 'too_long', 'unsupported_codec', 'not_a_video', 'decode_failed', 'unauthorized'] as const)
      expect(canRetrySame({ kind }), kind).toBe(false)
  })
})
