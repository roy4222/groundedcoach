import { afterEach, describe, expect, it, vi } from 'vitest'
import { getSetting, setSetting } from '@/lib/settings'
import { DEMO_USER_IDS, ensureUserId, newUserId, USER_ID_PATTERN } from './user'

afterEach(() => {
  vi.unstubAllGlobals()
  setSetting('userId', '')
})

describe('userId', () => {
  it('第一次開站：產生合 C1c 格式的隨機代號並存進設定；之後沿用', () => {
    expect(getSetting('userId')).toBe('')
    const id = ensureUserId()
    expect(id).toMatch(USER_ID_PATTERN)
    expect(getSetting('userId')).toBe(id)
    expect(ensureUserId()).toBe(id)
  })

  it('示範帳號合格式、沿用；不合格式的舊值換掉', () => {
    for (const demo of DEMO_USER_IDS) {
      setSetting('userId', demo)
      expect(ensureUserId()).toBe(demo)
    }
    setSetting('userId', 'Has/Slash')
    expect(ensureUserId()).toMatch(USER_ID_PATTERN)
  })

  it('沒有 randomUUID（手機用 http 開站）時也產生得出來', () => {
    vi.stubGlobal('crypto', { getRandomValues: (a: Uint8Array) => a.fill(171) })
    expect(newUserId()).toBe('ab'.repeat(16))
    expect(newUserId()).toMatch(USER_ID_PATTERN)
  })
})
