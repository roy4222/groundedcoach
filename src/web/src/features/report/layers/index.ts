import type { ComponentType } from 'react'
import type { Lang } from '@/lib/i18n'
import type { OverlayFrame, Viewport } from '../frames'
import type { AnalysisData } from '../useAnalysisData'

export type { Viewport }

/** 畫了哪些東西、畫在哪（CSS px）。給測試與之後點選用。 */
export type Drawn = Record<string, { x: number; y: number }>

/** 圖層除了這一幀之外拿得到的東西：整份資料（session、series…）、播放頭的時間、語言（ROY-645 加）。 */
export type LayerEnv = { data: AnalysisData; t: number; lang: Lang }

export type LayerCaptionProps = { env: LayerEnv; frame: OverlayFrame | null; viewport: Viewport | null }

/**
 * 影片上的圖層外掛點：`layers/<圖層>.ts`（要畫 Caption 就用 .tsx）預設匯出 LayerDef 就自動出現（含開關），不用改這個檔。
 * draw 畫在疊在影片上的畫布；ctx 已經換算好裝置像素，座標用 CSS px。
 * Caption（選填）：圖層打開時顯示在影片下方的文字（出處、這一幀為什麼沒畫）。
 * 字串檔放 `layers/<圖層>.strings.ts`，不會被當成圖層。
 */
export type LayerDef = {
  id: string
  order: number
  defaultOn: boolean
  label: Record<Lang, string>
  draw: (ctx: CanvasRenderingContext2D, frame: OverlayFrame, viewport: Viewport, env: LayerEnv) => Drawn | void
  Caption?: ComponentType<LayerCaptionProps>
}

export function collectLayers(modules: Record<string, LayerDef>): LayerDef[] {
  const seen = new Set<string>()
  return Object.entries(modules)
    .map(([file, def]) => {
      if (!def || typeof def.id !== 'string' || typeof def.draw !== 'function')
        throw new Error(`${file}：預設匯出要是 {id, order, defaultOn, label, draw}`)
      if (seen.has(def.id)) throw new Error(`圖層 ${def.id} 重複（${file}）`)
      seen.add(def.id)
      return def
    })
    .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id))
}

export const layers = collectLayers(
  import.meta.glob<LayerDef>(['./*.{ts,tsx}', '!./index.ts', '!./*.test.{ts,tsx}', '!./*.strings.ts'], {
    eager: true,
    import: 'default',
  }),
)
