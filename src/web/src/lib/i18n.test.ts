import { describe, expect, it } from 'vitest'
import { findMissing, pick, type Strings } from './i18n'

// 全站的字串檔（features/**/*strings.ts、app/strings.ts）；新畫面加了字串檔會自動被檢查。
const files = import.meta.glob<Strings>('/src/**/*strings.ts', { eager: true, import: 'default' })

describe('字串缺漏', () => {
  it('至少掃到外殼與設定頁的字串檔', () => {
    expect(Object.keys(files)).toEqual(expect.arrayContaining(['/src/app/strings.ts', '/src/features/settings/strings.ts']))
  })

  it.each(Object.keys(files))('%s：英文、中文的鍵一樣多，都不是空字串', (file) => {
    expect(findMissing(files[file]!)).toEqual([])
  })

  it('findMissing 抓得到少鍵、空字串、多出來的鍵', () => {
    expect(findMissing({ en: { a: 'A', b: 'B' }, zh: { a: '甲', b: ' ' } })).toEqual(['zh.b'])
    expect(findMissing({ en: { a: 'A' }, zh: { a: '甲', extra: '多' } })).toEqual(['en.extra'])
  })
})

describe('pick', () => {
  const s = { en: { title: 'Settings', hint: 'Hint' }, zh: { title: '設定', hint: '' } }

  it('照語言取字串；中文缺的退回英文', () => {
    expect(pick(s, 'en')).toEqual({ title: 'Settings', hint: 'Hint' })
    expect(pick(s, 'zh')).toEqual({ title: '設定', hint: 'Hint' })
  })
})
