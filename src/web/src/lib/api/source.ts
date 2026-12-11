import { getSetting, type Settings } from '@/lib/settings'
import { ApiError } from './errors'

/**
 * 資料來源：設定的 mode 決定這次請求打哪裡。`sources/<模式>.ts` 預設匯出一個 Source 就自動註冊
 * （本票做 mock、live；replay 由 D8b1 加檔）。切 mode 不用重新整理，下一個請求就換。
 */
export type Mode = Settings['mode']

export type Source = {
  mode: Mode
  /** 網址前綴；空字串＝同源 */
  base: () => string
  /** 這個來源要多帶的標頭（例：live 的守門標頭） */
  headers: () => Record<string, string>
  /** 選填：不走網路的來源（例：重播）自己回 Response；沒有就用瀏覽器的 fetch／XHR */
  fetch?: (url: string, init: RequestInit) => Promise<Response>
}

const ORDER: Mode[] = ['mock', 'live', 'replay']

export function collectSources(modules: Record<string, Source>): Map<Mode, Source> {
  const table = new Map<Mode, Source>()
  for (const [file, source] of Object.entries(modules)) {
    if (!ORDER.includes(source?.mode)) throw new Error(`${file}：預設匯出要是 Source，mode 是 ${ORDER.join('｜')}`)
    if (table.has(source.mode)) throw new Error(`${file}：mode ${source.mode} 已經有來源了`)
    table.set(source.mode, source)
  }
  return table
}

const sources = collectSources(
  import.meta.glob<Source>(['./sources/*.ts', '!./sources/*.test.ts'], { eager: true, import: 'default' }),
)

/** 有來源檔的模式，照 mock、live、replay 排。 */
export function availableModes(): Mode[] {
  return ORDER.filter((m) => sources.has(m))
}

/** 在來源表裡找某個模式；沒有就丟 no_source。表由呼叫端給（測試不用依賴 sources/ 底下實際有哪些檔）。 */
export function sourceFor(table: Map<Mode, Source>, mode: Mode): Source {
  const source = table.get(mode)
  if (!source) throw new ApiError('no_source', `沒有 ${mode} 模式的資料來源（lib/api/sources/${mode}.ts）`)
  return source
}

export function currentSource(): Source {
  return sourceFor(sources, getSetting('mode'))
}
