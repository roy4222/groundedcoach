import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ProfileUpdate, UserProfile } from '@contracts/user_profile'
import { setSetting } from '@/lib/settings'
import { loadProfile, ProfileInvalid, saveProfile } from './api'
import { fieldOf, fromProfile, reason, toDraft, type FormValues } from './draft'
import strings from './strings'

// 合約的範例檔（C1c），一個字都不改，直接當後端回應。
const fixtures = import.meta.glob<unknown>('../../../../../contracts/fixtures/user_profile/*.json', {
  eager: true,
  import: 'default',
})
const fixture = (name: string) =>
  structuredClone(fixtures[Object.keys(fixtures).find((k) => k.endsWith(`/${name}`))!]) as Record<string, unknown>

const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>()
const respond = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }))
const USER = 'u-631-test'

/** 後端（mock）存好後回的樣子：路徑上的 user_id＋送來的欄位＋後端填的欄位。 */
const savedEcho = (_url: string, init: RequestInit) =>
  respond({ user_id: USER, ...JSON.parse(String(init.body)), updated_at: '2026-12-11T10:00:00+08:00', is_demo: false, is_default: false })

const form = (patch: Partial<FormValues> = {}): FormValues => ({
  nickname: ' Alex ',
  level: 'intermediate',
  weekly_frequency: '3',
  sex: '',
  height_cm: '172',
  weight_kg: '68.5',
  injuries: { shoulder: ' old strain ', knee: '' },
  ...patch,
})

beforeEach(() => {
  const data = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  })
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
  setSetting('mode', 'mock')
})

afterEach(() => vi.unstubAllGlobals())

describe('送出的 JSON 照合約', () => {
  it('表單轉出的 body 通過合約 ProfileUpdate；回應通過 UserProfile', async () => {
    fetchMock.mockImplementation(savedEcho)
    const saved = await saveProfile(USER, toDraft(form(), 'zh'))

    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe(`/api/users/${USER}/profile`)
    expect(init.method).toBe('PUT')
    const body = JSON.parse(String(init.body))
    expect(ProfileUpdate.safeParse(body).success).toBe(true)
    expect(body).toEqual({
      nickname: 'Alex',
      level: 'intermediate',
      weekly_frequency: 3,
      sex: null,
      height_cm: 172,
      weight_kg: 68.5,
      injuries: [
        { area: 'shoulder', note: 'old strain' },
        { area: 'knee', note: null },
      ],
      lang: 'zh',
    })
    expect(UserProfile.safeParse(saved).success).toBe(true)
  })

  it('合約的 3 位示範使用者讀進表單再轉回去，仍通過 ProfileUpdate', () => {
    for (const name of ['demo_novice.json', 'demo_injured.json', 'demo_advanced.json', 'default.json']) {
      const p = UserProfile.parse(fixture(name))
      expect(ProfileUpdate.safeParse(toDraft(fromProfile(p), p.lang)).success, name).toBe(true)
    }
  })
})

describe('守門：不合合約就不送 PUT', () => {
  it('身高 30、體重 -5：丟 ProfileInvalid、帶原因，fetch 一次都沒叫', async () => {
    const draft = toDraft(form({ height_cm: '30', weight_kg: '-5' }), 'en')
    const err = await saveProfile(USER, draft).catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ProfileInvalid)
    const issues = (err as ProfileInvalid).issues
    // 門檻取自合約 C1c：身高 ≥50、體重 >0（PM 12/11）
    expect(Object.fromEntries(issues.map((i) => [fieldOf(i, draft), reason(i, strings.en)]))).toEqual({
      height_cm: 'Must be at least 50.',
      weight_kg: 'Must be more than 0.',
    })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('繞過表單直接呼叫也擋：程度不在合約裡、多出欄位、不是數字', async () => {
    const good = toDraft(form(), 'en')
    for (const bad of [{ ...good, level: 'expert' }, { ...good, is_demo: true }, { ...good, height_cm: Number('abc') }, null])
      await expect(saveProfile(USER, bad)).rejects.toBeInstanceOf(ProfileInvalid)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('瀏覽器認不得的數字（badInput）不會變成「不填」：送 NaN 給合約擋，原因是「請填數字」（整數欄也是：NaN 先被當成不是數字）', async () => {
    const draft = toDraft(form({ weight_kg: '', weekly_frequency: '' }), 'zh', ['weight_kg', 'weekly_frequency'])
    expect(draft.weight_kg).toBeNaN()
    expect(draft.weekly_frequency).toBeNaN()
    const err = await saveProfile(USER, draft).catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ProfileInvalid)
    const by = Object.fromEntries((err as ProfileInvalid).issues.map((i) => [fieldOf(i, draft), reason(i, strings.zh)]))
    expect(by).toEqual({ weight_kg: '請填數字。', weekly_frequency: '請填數字。' })
    expect(fetchMock).not.toHaveBeenCalled()
    // 沒標 badInput 的空白欄位照舊是「不填」
    expect(toDraft(form({ weight_kg: '' }), 'zh').weight_kg).toBeNull()
  })

  it('擋下原因換成介面語言，門檻取自合約', () => {
    const draft = toDraft(form({ weekly_frequency: '2.5', height_cm: '400', nickname: 'x'.repeat(41), weight_kg: 'abc' }), 'zh')
    const r = ProfileUpdate.safeParse(draft)
    expect(r.success).toBe(false)
    const by = Object.fromEntries(r.error!.issues.map((i) => [fieldOf(i, draft), reason(i, strings.zh)]))
    expect(by).toEqual({ weekly_frequency: '請填整數。', height_cm: '最多 250。', nickname: '最多 40 個字。', weight_kg: '請填數字。' })
  })
})

describe('mock 另存一份在瀏覽器，live 以後端為準', () => {
  it('mock：存好後重新讀，拿到剛存的那份、不打 API', async () => {
    fetchMock.mockImplementation(savedEcho)
    await saveProfile(USER, toDraft(form(), 'en'))
    fetchMock.mockClear()
    const p = await loadProfile(USER)
    expect(p.nickname).toBe('Alex')
    expect(p.is_default).toBe(false)
    expect(fetchMock).not.toHaveBeenCalled()
    // 別的使用者不會拿到這份
    fetchMock.mockImplementation(() => respond({ ...fixture('default.json'), user_id: 'someone-else' }))
    expect((await loadProfile('someone-else')).is_default).toBe(true)
  })

  it('live：不讀瀏覽器那份，一律問後端', async () => {
    fetchMock.mockImplementation(savedEcho)
    await saveProfile(USER, toDraft(form(), 'en'))
    setSetting('mode', 'live')
    fetchMock.mockReset()
    fetchMock.mockImplementation(() => respond({ ...fixture('default.json'), user_id: USER }))
    expect((await loadProfile(USER)).is_default).toBe(true)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})
