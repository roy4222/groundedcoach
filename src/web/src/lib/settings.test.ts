import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// 每個測試換一份全新的模組（模組內有訂閱者與備援記憶），瀏覽器的部分用假的。
type SettingsModule = typeof import('./settings')

class FakeStorage implements Storage {
  data = new Map<string, string>()
  broken = false
  get length() {
    return this.data.size
  }
  clear() {
    this.data.clear()
  }
  getItem(key: string) {
    if (this.broken) throw new Error('SecurityError')
    return this.data.get(key) ?? null
  }
  key(i: number) {
    return [...this.data.keys()][i] ?? null
  }
  removeItem(key: string) {
    this.data.delete(key)
  }
  setItem(key: string, value: string) {
    if (this.broken) throw new Error('QuotaExceededError')
    this.data.set(key, value)
  }
}

let store: FakeStorage
let win: EventTarget
let s: SettingsModule

beforeEach(async () => {
  store = new FakeStorage()
  win = new EventTarget()
  vi.stubGlobal('localStorage', store)
  vi.stubGlobal('window', win)
  vi.resetModules()
  s = await import('./settings')
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

/** 模擬別的分頁改了 localStorage（瀏覽器只在「別的」分頁觸發 storage 事件）。 */
function otherTabWrites(key: string, raw: string) {
  store.data.set(key, raw)
  win.dispatchEvent(Object.assign(new Event('storage'), { key }))
}

describe('settings', () => {
  it('沒存過時回預設值：mock、英文、沒同意送雲端、其他空字串', () => {
    expect(s.SETTING_KEYS).toEqual(['mode', 'apiBase', 'accessCode', 'lang', 'userId', 'consentCloud'])
    for (const key of s.SETTING_KEYS) {
      expect(s.getSetting(key)).toBe(s.DEFAULT_SETTINGS[key])
    }
    expect(s.getSetting('mode')).toBe('mock')
    expect(s.getSetting('lang')).toBe('en')
  })

  it('存進瀏覽器，重新載入模組後還在', async () => {
    s.setSetting('mode', 'replay')
    s.setSetting('apiBase', 'https://api.example.test')
    expect(store.data.get('gc.settings.mode')).toBe('"replay"')

    vi.resetModules()
    const reloaded: SettingsModule = await import('./settings')
    expect(reloaded.getSetting('mode')).toBe('replay')
    expect(reloaded.getSetting('apiBase')).toBe('https://api.example.test')
  })

  it('瀏覽器裡的壞值（不是 JSON、不在選項內、型別錯）一律回預設值', () => {
    store.data.set('gc.settings.mode', 'not json')
    store.data.set('gc.settings.lang', '"fr"')
    store.data.set('gc.settings.userId', '42')
    expect(s.getSetting('mode')).toBe('mock')
    expect(s.getSetting('lang')).toBe('en')
    expect(s.getSetting('userId')).toBe('')
  })

  it('寫入不合格的值直接丟錯，不存也不通知', () => {
    const listener = vi.fn()
    s.subscribe(listener)
    expect(() => s.setSetting('mode', 'offline' as never)).toThrow()
    expect(store.data.has('gc.settings.mode')).toBe(false)
    expect(listener).not.toHaveBeenCalled()
  })

  it('subscribe：改了就收到哪個鍵；取消後不再收到', () => {
    const listener = vi.fn()
    const unsubscribe = s.subscribe(listener)
    s.setSetting('lang', 'zh')
    expect(listener).toHaveBeenCalledExactlyOnceWith('lang')

    unsubscribe()
    s.setSetting('lang', 'en')
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('別的分頁改了也會通知；不是設定的鍵不理', () => {
    const listener = vi.fn()
    s.subscribe(listener)
    otherTabWrites('gc.settings.mode', '"live"')
    otherTabWrites('someone.else', '"x"')
    expect(listener).toHaveBeenCalledExactlyOnceWith('mode')
    expect(s.getSetting('mode')).toBe('live')
  })

  it('別的分頁清空 localStorage：每個鍵都通知', () => {
    const listener = vi.fn()
    s.subscribe(listener)
    win.dispatchEvent(Object.assign(new Event('storage'), { key: null }))
    expect(listener.mock.calls.map(([key]) => key)).toEqual(s.SETTING_KEYS)
  })

  it('瀏覽器不給存（隱私設定、容量滿）時，這個分頁內照樣記得', () => {
    store.broken = true
    const listener = vi.fn()
    s.subscribe(listener)
    s.setSetting('accessCode', 'abc')
    expect(s.getSetting('accessCode')).toBe('abc')
    expect(listener).toHaveBeenCalledWith('accessCode')
  })

  it('沒有瀏覽器（伺服器端、測試環境）也能讀寫', async () => {
    vi.unstubAllGlobals()
    vi.stubGlobal('localStorage', undefined)
    vi.stubGlobal('window', undefined)
    vi.resetModules()
    const bare: SettingsModule = await import('./settings')
    const unsubscribe = bare.subscribe(() => {})
    bare.setSetting('userId', 'demo_novice')
    expect(bare.getSetting('userId')).toBe('demo_novice')
    unsubscribe()
  })
})

describe('展示用建置的預設資料來源（VITE_GC_DEFAULT_MODE）', () => {
  /** 換一份全新的模組：DEFAULT_SETTINGS 在載入模組時讀環境變數。 */
  async function loadWith(value: string | undefined): Promise<SettingsModule> {
    vi.stubEnv('VITE_GC_DEFAULT_MODE', value)
    vi.resetModules()
    return import('./settings')
  }

  it('程式預設（沒設）是 mock', async () => {
    const plain = await loadWith(undefined)
    expect(import.meta.env.VITE_GC_DEFAULT_MODE).toBeUndefined()
    expect(plain.DEFAULT_SETTINGS.mode).toBe('mock')
    expect(plain.getSetting('mode')).toBe('mock')
  })

  it('設了 live：沒存過時預設接真後端；使用者切過的照他切的', async () => {
    const demo = await loadWith('live')
    expect(demo.DEFAULT_SETTINGS.mode).toBe('live')
    expect(demo.getSetting('mode')).toBe('live')
    demo.setSetting('mode', 'mock')
    expect(demo.getSetting('mode')).toBe('mock')
  })

  it('值不對（打錯字、空字串）維持 mock', async () => {
    expect((await loadWith('Live')).getSetting('mode')).toBe('mock')
    expect((await loadWith('')).getSetting('mode')).toBe('mock')
  })

  it('ROY-811：舊站存過 mode=mock 的瀏覽器，換成預設 live 的建置後改接真後端（只遷移一次）', async () => {
    store.setItem('gc.settings.mode', JSON.stringify('mock'))
    const demo = await loadWith('live')
    expect(demo.getSetting('mode')).toBe('live')
    expect(store.getItem(demo.LIVE_DEFAULT_MIGRATED)).toBe('1')
    // 遷移過後使用者自己切回 mock：重新載入也照他切的，不會再被改回 live
    demo.setSetting('mode', 'mock')
    const again = await loadWith('live')
    expect(again.getSetting('mode')).toBe('mock')
  })

  it('ROY-811：遷移只動 mock；存的是 replay 照舊，其他設定不動', async () => {
    store.setItem('gc.settings.mode', JSON.stringify('replay'))
    store.setItem('gc.settings.lang', JSON.stringify('zh'))
    const demo = await loadWith('live')
    expect(demo.getSetting('mode')).toBe('replay')
    expect(demo.getSetting('lang')).toBe('zh')
  })

  it('ROY-811：建置預設不是 live（本機、e2e、workers.dev 的 mock 站）不遷移、不寫記號', async () => {
    store.setItem('gc.settings.mode', JSON.stringify('mock'))
    const plain = await loadWith(undefined)
    expect(plain.getSetting('mode')).toBe('mock')
    expect(store.getItem(plain.LIVE_DEFAULT_MIGRATED)).toBeNull()
  })

  it('ROY-811：瀏覽器不給讀寫時不擋載入，照預設值走', async () => {
    store.broken = true
    const demo = await loadWith('live')
    expect(demo.getSetting('mode')).toBe('live')
  })
})
