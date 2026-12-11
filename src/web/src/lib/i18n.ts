import { useMemo, useSyncExternalStore } from 'react'
import { getSetting, subscribe, type Settings } from './settings'

/**
 * 介面字串：每個畫面一個字串檔（`features/<畫面>/strings.ts`），英文是正本、預設英文。
 * 沿用期中中英對照表的精神（期中 `gradio_app.py:33-74`），但拆到各畫面，避免每張票都改同一個檔。
 */
export type Lang = Settings['lang']
export const LANGS = ['en', 'zh'] as const satisfies readonly Lang[]

/** `<html lang>` 用的值（螢幕報讀、字型選擇看這個）。 */
export const HTML_LANG: Record<Lang, string> = { en: 'en', zh: 'zh-Hant' }

export type Strings<K extends string = string> = { en: Record<K, string>; zh: Record<K, string> }

/** 寫字串檔用：鍵以英文為準，中文少鍵或多鍵都會型別錯誤。 */
export function defineStrings<const K extends string>(strings: {
  en: Record<K, string>
  zh: NoInfer<Record<K, string>>
}): Strings<K> {
  return strings
}

/** 檢查字串檔：每種語言都要有英文的每個鍵、不能是空字串，也不能多出英文沒有的鍵。 */
export function findMissing(strings: Strings): string[] {
  const keys = new Set([...Object.keys(strings.en ?? {}), ...Object.keys(strings.zh ?? {})])
  const problems: string[] = []
  for (const lang of LANGS)
    for (const key of keys) {
      const value: unknown = strings[lang]?.[key]
      if (typeof value !== 'string' || value.trim() === '') problems.push(`${lang}.${key}`)
    }
  return problems.sort()
}

/** 取某語言的字串；缺的鍵退回英文。 */
export function pick<K extends string>(strings: Strings<K>, lang: Lang): Record<K, string> {
  if (lang === 'en') return strings.en
  const merged = { ...strings.en }
  for (const [key, value] of Object.entries(strings[lang]) as [K, string][]) if (value) merged[key] = value
  return merged
}

export function useLang(): Lang {
  return useSyncExternalStore(subscribe, () => getSetting('lang'))
}

/** 畫面裡用：`const t = useStrings(strings); t.title`。切語言會重新渲染。 */
export function useStrings<K extends string>(strings: Strings<K>): Record<K, string> {
  const lang = useLang()
  return useMemo(() => pick(strings, lang), [strings, lang])
}
